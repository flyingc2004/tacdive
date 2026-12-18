"""One foreground owner for both services. No attach to existing simulation."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time

import requests

ROOT = Path(__file__).resolve().parents[1]
ACTIVE = ROOT / ".runtime/owner.json"
LOCAL = "127.0.0.1"
stopping = False
# The reference 44014 process used about 8.7 GiB after startup. Leave
# headroom for Kit, PhysX and planning when waiting for a GPU.
START_FREE_MIB = 11 * 1024
GPUS = range(8)
POLL_SECONDS = 5


def stop(*_):
    global stopping
    stopping = True


def boot_id(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[-1].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def manage(job):
    opts = json.loads(ACTIVE.read_text()) if ACTIVE.exists() else {}
    if not opts or not opts["start"] or boot_id(opts["pid"]) != opts["start"]:
        raise SystemExit("No active session.")
    if job == "stop":
        os.kill(opts["pid"], signal.SIGTERM)
        print("Requested shutdown.")
        return
    d = Path(opts["dir"])
    print("Server PID", opts["pid"], "·", d)
    if (d / "ready").exists():
        show_url(d, opts["web"])
    elif (d / "waiting-gpu").exists():
        status = d / "gpu-status"
        print(status.read_text() if status.exists() else f"Waiting for GPU {opts['gpu']}.")
    else:
        print("Starting simulation…")


def show_url(runtime, port):
    print("Mac tunnel:", f"ssh -N -L {LOCAL}:{port}:{LOCAL}:{port} <server>")
    print(f"Private link: http://{LOCAL}:{port}/#" + (runtime / "web.key").read_text().strip())


def spawn(command, output, env):
    with output.open("w") as log:
        return subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=env, start_new_session=True)


def shutdown(child, grace):
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()


def ready(child, port, path, headers, timeout, runtime):
    http = requests.Session()
    http.trust_env = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not stopping:
        if child.poll() is not None:
            raise SystemExit(f"Service exited ({child.returncode}). Check logs in {runtime}")
        try:
            res = http.get(f"http://{LOCAL}:{port}{path}", headers=headers, timeout=3)
            if res.status_code == 200 and res.json()["task"] == "weight_classify":
                return
        except requests.RequestException:
            pass
        time.sleep(.6)
    raise SystemExit("Stopped." if stopping else f"Startup timed out. Check {runtime}")


def verify_gpu(runtime, pid, gpu):
    uuid = (runtime / "gpu.uuid").read_text().strip()
    out = subprocess.check_output(["nvidia-smi", "--query-compute-apps=pid,gpu_uuid",
                                   "--format=csv,noheader"], text=True, timeout=20)
    ids = {row.split(",")[1].strip() for row in out.splitlines()
           if row.partition(",")[0].strip() == str(pid)}
    text = (runtime / "server.log").read_text(errors="replace")
    renderers = set(re.findall(r"^\|\s*(\d+)\s*\|[^|]*\|\s*Yes:", text, re.M))
    if ids != {uuid} or renderers != {str(gpu)} or f"renderer={gpu} cuda_count=1" not in text:
        raise SystemExit(f"GPU {gpu} isolation check failed. CUDA={ids}, renderer={renderers}")
    print(f"Verified simulation and renderer on GPU {gpu}.")


def gpu_memory(gpu):
    if gpu != "auto":
        free = subprocess.check_output(
            ["nvidia-smi", "-i", str(gpu), "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            timeout=10, text=True)
        return {gpu: int(free.strip())}
    rows = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=index,memory.free", "--format=csv,noheader,nounits"],
        timeout=10, text=True)
    free = {}
    for row in rows.splitlines():
        try:
            index, mib = map(int, row.split(","))
        except ValueError:
            continue  # e.g. a device returning N/A
        if index in GPUS:
            free[index] = mib
    return free


def write_atomic(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def wait_for_gpu(gpu, stable_seconds=10, status=None):
    """Check all candidates in one poll, with a separate streak for each physical GPU."""
    consecutive = {}
    next_notice = 0
    while not stopping:
        try:
            free = gpu_memory(gpu)
        except subprocess.SubprocessError as exc:
            if gpu != "auto":
                raise SystemExit(f"Cannot read GPU {gpu} memory. Simulation not started.") from exc
            free = {}  # A failed poll breaks all streaks.
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Cannot read GPU {gpu} memory. Simulation not started.") from exc
        if stopping:
            break
        consecutive = {i: consecutive.get(i, -1) + 1 for i, mib in free.items() if mib >= START_FREE_MIB}
        eligible = [i for i, intervals in consecutive.items() if intervals * POLL_SECONDS >= stable_seconds]
        if eligible:
            selected = max(eligible, key=lambda i: (free[i], -i))
            print(f"GPU {selected} has {free[selected]} MiB free. Starting Isaac Sim.", flush=True)
            return selected
        devices = GPUS if gpu == "auto" else [gpu]
        details = " ".join(f"{i}={free.get(i, 'N/A')}" for i in devices)
        message = (f"Waiting for GPU {'0-7' if gpu == 'auto' else gpu}: {details} MiB free. "
                   f"Need {START_FREE_MIB} MiB for {stable_seconds} seconds. Ctrl+C cancels.")
        if status:
            write_atomic(status, message)
        if time.monotonic() >= next_notice:
            print(message, flush=True)
            next_notice = time.monotonic() + 60
        time.sleep(POLL_SECONDS)
    raise SystemExit("Cancelled before starting Isaac Sim.")


def check_ports(args):
    for p in (args.port, args.web):
        if not 1024 <= p <= 65535:
            raise SystemExit("Choose a port in 1024–65535.")
        with socket.socket() as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                check.bind((LOCAL, p))
            except OSError:
                raise SystemExit(f"Port {p} unavailable. Existing sessions were left alone.")


def start(args):
    os.umask(0o077)
    ACTIVE.parent.mkdir(exist_ok=True, mode=0o700)
    lock = (ACTIVE.parent / "run.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("This checkout already has a session. Use scripts/status.sh.")
    if args.port == args.web or not 0 <= args.seed < 2**32:
        raise SystemExit("Set distinct ports and a non-negative 32-bit seed.")
    check_ports(args)
    if not Path(os.getenv("CAPX_CHROMIUM", ROOT / ".runtime/tools/chromium")).is_file():
        raise SystemExit("Missing replay browser. Run scripts/setup-browser.sh first.")
    if not (ROOT/"frontend/app.js").is_file():
        subprocess.run(["./scripts/build.sh"], check=True)
    runtime = Path(tempfile.mkdtemp(dir="/tmp", prefix="capx-vision."))
    print("Local logs:", runtime)
    opts = dict(port=args.port, web=args.web, seed=args.seed, gpu=args.gpu, gpu_request=args.gpu, dir=str(runtime),
                allow_geometry=not args.vision_only, tactile_mode=args.tactile,
                pid=os.getpid(), start=boot_id(os.getpid()))
    def set_gpu(gpu):
        opts["gpu"] = gpu
        data = json.dumps(opts)
        write_atomic(runtime / "session.json", data)
        write_atomic(ACTIVE, data)

    for key in ("internal.key", "web.key"):
        (runtime / key).write_text(secrets.token_urlsafe(32))
    set_gpu(args.gpu)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGHUP, stop)
    sim = web = None
    try:
        env = dict(os.environ, VISION_RUNTIME=str(runtime),
                   VISION_ALLOW_GEOMETRY="0" if args.vision_only else "1",
                   VISION_TACTILE="0" if args.tactile == "off" else "1",
                   VISION_NATIVE_RENDER="1" if args.native_render else "0",
                   VISION_SKILLOPT_KIT="1" if args.skillopt_kit else "0")
        gpu = args.gpu
        auto = gpu == "auto"
        log = runtime / "server.log"
        while True:
            if auto or args.wait_gpu:
                (runtime/"waiting-gpu").touch()
                gpu = wait_for_gpu(args.gpu, args.gpu_stable_seconds, runtime / "gpu-status")
                check_ports(args)
                set_gpu(gpu)
                (runtime/"waiting-gpu").unlink()
            if stopping:
                raise SystemExit("Cancelled before starting Isaac Sim.")
            sim = spawn(["./scripts/simulator.sh", str(runtime), str(args.port), str(args.seed), str(gpu)],
                        log, env)
            try:
                ready(sim, args.port, "/health", {"X-Sim-Key": (runtime/"internal.key").read_text()}, 900, runtime)
                break
            except SystemExit:
                # Memory can be taken between selection and Kit startup. Only
                # retry an exited simulator before the web session exists.
                if (not auto or stopping or sim.poll() is None or
                        not re.search(r"CUDA.*out of memory|VK_ERROR_OUT_OF_DEVICE_MEMORY",
                                      log.read_text(errors="replace"), re.I)):
                    raise
                log.rename(runtime / f"server.oom-gpu{gpu}-{sim.pid}.log")
                (runtime / "rgb.sock").unlink(missing_ok=True)
                set_gpu("auto")
                print(f"GPU {gpu} ran out of memory during startup. Resuming GPU search.", flush=True)
        verify_gpu(runtime, sim.pid, gpu)
        web = spawn([sys.executable, "-u", "-m", "backend.api.server"], runtime/"web.log", env)
        ready(web, args.web, "/api/v1/state", {"Authorization":"Bearer "+(runtime/"web.key").read_text()},
              60, runtime)
        (runtime/"ready").touch()
        print("Tactile display:", args.tactile)
        show_url(runtime, args.web)
        print("Ctrl+C closes both processes.")
        while not stopping:
            if sim.poll() is not None or web.poll() is not None:
                raise SystemExit(f"Service stopped. Check logs in {runtime}.")
            time.sleep(.4)
    finally:
        shutdown(web, 20)
        shutdown(sim, 30)
        for item in ("ready", "waiting-gpu", "internal.key", "web.key", "rgb.sock"):
            (runtime/item).unlink(missing_ok=True)
        ACTIVE.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["start", "status", "stop"])
    parser.add_argument("--task", default="weight_classify", choices=["weight_classify"])
    parser.add_argument("--gpu", default="auto", choices=["auto", *GPUS],
                        type=lambda s: s if s == "auto" else int(s),
                        help="Wait for any GPU 0-7 (default), or select a physical GPU")
    parser.add_argument("--port", default=8120, type=int)
    parser.add_argument("--web", default=8765, type=int)
    parser.add_argument("--seed", default=44014, type=int)
    parser.add_argument("--vision-only", action="store_true",
                        help="Disable simulator object and grasp geometry for this session")
    parser.add_argument("--tactile", choices=("off", "raw", "features"), default="off",
                        help="Fingertip display for the entire session: off, images + depth, "
                             "or images + depth + CaP-X features. Does not change grasp control.")
    parser.add_argument("--wait-gpu", action="store_true",
                        help="Check for at least 11 GiB free on the selected GPU every 5 seconds")
    parser.add_argument("--gpu-stable-seconds", type=int, choices=(10, 30, 60, 120),
                        help="Required continuous headroom (default: auto 60s, fixed GPU with --wait-gpu 10s)")
    parser.add_argument("--native-render", action="store_true",
                        help="Use the native task render cadence without extra updates during motion")
    parser.add_argument("--skillopt-kit", action="store_true",
                        help="Use the SkillOpt camera kit and viewport with livestream disabled")
    args = parser.parse_args()
    if args.job == "start":
        if args.gpu_stable_seconds is None:
            args.gpu_stable_seconds = 60 if args.gpu == "auto" else 10
        start(args)
    else:
        manage(args.job)
