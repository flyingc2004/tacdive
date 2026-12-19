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
sys.path.insert(0, str(ROOT))
from backend.tasks import TASKS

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


def ready(child, port, path, headers, timeout, runtime, task):
    http = requests.Session()
    http.trust_env = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not stopping:
        if child.poll() is not None:
            raise SystemExit(f"Service exited ({child.returncode}). Check logs in {runtime}")
        try:
            res = http.get(f"http://{LOCAL}:{port}{path}", headers=headers, timeout=3)
            if res.status_code == 200 and res.json().get("task") == task:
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


def idle_gpu_memory():
    """Exclude compute jobs even when idle; tolerate a small display context."""
    cards = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=index,uuid,memory.free,memory.used,utilization.gpu",
         "--format=csv,noheader,nounits"], timeout=10, text=True)
    busy = subprocess.check_output(
        ["nvidia-smi", "--query-compute-apps=gpu_uuid", "--format=csv,noheader"],
        timeout=10, text=True)
    active = {line.strip() for line in busy.splitlines() if line.strip()}
    if any(not uuid.startswith("GPU-") for uuid in active):
        return {}
    free = {}
    for line in cards.splitlines():
        try:
            index, uuid, available, used, util = map(str.strip, line.split(","))
            index, available, used, util = map(int, (index, available, used, util))
        except ValueError:
            continue
        if (index in GPUS and uuid.startswith("GPU-") and uuid not in active
                and 0 <= used <= 512 and 0 <= util <= 5):
            free[index] = available
    return free


def write_atomic(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def wait_for_gpu(gpu, stable_seconds=10, status=None, idle_only=False):
    """Check all candidates in one poll, with a separate streak for each physical GPU."""
    consecutive = {}
    next_notice = 0
    while not stopping:
        try:
            free = idle_gpu_memory() if idle_only else gpu_memory(gpu)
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
        missing = "busy/unavailable" if idle_only else "N/A"
        details = " ".join(f"{i}={free.get(i, missing)}" for i in devices)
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


def rotate_session(runtime, opts):
    change = json.loads((runtime / "switch.json").read_text())
    task, seed, mode = change["task"], change["seed"], change["tactile_mode"]
    if task not in TASKS or mode not in ("off", "raw", "features") or type(seed) is not int or not 0 <= seed < 2**32:
        raise SystemExit("Invalid switch request")
    archive = runtime / f"previous-{time.time_ns()}"
    archive.mkdir()
    for name in ("session.json", "server.log", "web.log", "actions.private", "calibration.private",
                 "tacex.json", "switch.json", "recordings", "frames"):
        if (runtime / name).exists():
            (runtime / name).rename(archive / name)
    for name in ("sim.pid", "rgb.sock"):
        (runtime / name).unlink(missing_ok=True)
    (runtime / "internal.key").write_text(secrets.token_urlsafe(32))
    opts.update(task=task, seed=seed, tactile_mode=mode)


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
                allow_geometry=not args.vision_only, tactile_mode=args.tactile, task=getattr(args, "task", "weight_classify"),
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
                   VISION_NATIVE_RENDER="1" if args.native_render else "0",
                   VISION_SKILLOPT_KIT="1" if args.skillopt_kit else "0")
        gpu = args.gpu
        auto = gpu == "auto"
        log = runtime / "server.log"
        while not stopping:
            env.update(TACDIVE_TASK=opts["task"], VISION_TACTILE="0" if opts["tactile_mode"] == "off" else "1")
            if auto or args.wait_gpu:
                (runtime/"waiting-gpu").touch()
                gpu = wait_for_gpu(args.gpu, args.gpu_stable_seconds, runtime / "gpu-status",
                                   idle_only=getattr(args, "idle_only", False))
                check_ports(args)
                set_gpu(gpu)
                (runtime/"waiting-gpu").unlink()
            if stopping:
                raise SystemExit("Cancelled before starting Isaac Sim.")
            print("Starting", opts["task"], "seed", opts["seed"], opts["tactile_mode"], flush=True)
            sim = spawn(["./scripts/simulator.sh", str(runtime), str(args.port), str(opts["seed"]), str(gpu)],
                        log, env)
            try:
                ready(sim, args.port, "/health", {"X-Sim-Key": (runtime/"internal.key").read_text()},
                      900, runtime, opts["task"])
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
                continue
            verify_gpu(runtime, sim.pid, gpu)
            web = spawn([sys.executable, "-u", "-m", "backend.api.server"], runtime/"web.log", env)
            ready(web, args.web, "/api/v1/state", {"Authorization":"Bearer "+(runtime/"web.key").read_text()},
                  60, runtime, opts["task"])
            (runtime/"ready").touch()
            show_url(runtime, args.web)
            print("Ctrl+C closes both processes.")
            while not stopping and not (runtime/"switch.json").exists():
                if sim.poll() is not None or web.poll() is not None:
                    raise SystemExit(f"Service stopped. Check logs in {runtime}.")
                time.sleep(.4)
            if stopping:
                break
            (runtime/"ready").unlink(missing_ok=True)
            # Uvicorn drains the accepted switch and closes the episode before Kit stops.
            shutdown(web, 20)
            shutdown(sim, 30)
            rotate_session(runtime, opts)
            set_gpu(args.gpu)
            check_ports(args)
    finally:
        shutdown(web, 20)
        shutdown(sim, 30)
        for item in ("ready", "waiting-gpu", "internal.key", "web.key", "rgb.sock"):
            (runtime/item).unlink(missing_ok=True)
        ACTIVE.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["start", "status", "stop"])
    parser.add_argument("--task", default="weight_classify", choices=tuple(TASKS))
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
    parser.add_argument("--idle-only", action="store_true",
                        help="With --gpu auto, require no compute jobs, <=512 MiB used and <=5%% utilization")
    parser.add_argument("--gpu-stable-seconds", type=int, choices=(10, 30, 60, 120),
                        help="Required continuous headroom (default: auto 60s, fixed GPU with --wait-gpu 10s)")
    parser.add_argument("--native-render", action="store_true",
                        help="Use the native task render cadence without extra updates during motion")
    parser.add_argument("--skillopt-kit", action="store_true",
                        help="Use the SkillOpt camera kit and viewport with livestream disabled")
    args = parser.parse_args()
    if args.job == "start":
        if args.idle_only and args.gpu != "auto":
            parser.error("--idle-only requires --gpu auto")
        if args.gpu_stable_seconds is None:
            args.gpu_stable_seconds = 60 if args.gpu == "auto" else 10
        start(args)
    else:
        manage(args.job)
