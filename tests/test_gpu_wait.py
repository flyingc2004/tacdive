import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import session


def test_idle_only_rejects_training_rendering_and_missing_samples(monkeypatch):
    sample = ("0,GPU-a,47000,100,0\n1,GPU-b,40000,7500,0\n2,GPU-c,48000,32,90\n"
              "3,GPU-d,48000,25,N/A\n4,GPU-e,48200,24,0")
    read = Mock(side_effect=[sample, "GPU-a\n", sample, "GPU-a\nGPU-e\n",
                             sample, "GPU-a\n", sample, "GPU-a\n", sample, "GPU-a\n"])
    monkeypatch.setattr(session, "stopping", False)
    monkeypatch.setattr(session.subprocess, "check_output", read)
    monkeypatch.setattr(session.time, "sleep", Mock())
    assert session.wait_for_gpu("auto", 10, idle_only=True) == 4
    assert read.call_count == 10


def test_switch_keeps_web_link_and_rotates_sim_key(tmp_path):
    opts = dict(web=8766, port=8126, seed=1, task="weight_classify", tactile_mode="off")
    for name in ("web.key", "internal.key", "server.log", "web.log", "sim.pid", "rgb.sock"):
        (tmp_path / name).write_text("prior")
    change = dict(task="bulb_tightening", seed=2, tactile_mode="features")
    (tmp_path / "switch.json").write_text(json.dumps(change))
    session.rotate_session(tmp_path,opts)
    assert opts == dict(web=8766,port=8126,**change)
    assert (tmp_path / "web.key").read_text()=="prior"
    assert (tmp_path / "internal.key").read_text()!="prior"
    assert next(tmp_path.glob("previous-*/server.log")).read_text()=="prior"
    for name in ("switch.json", "sim.pid", "rgb.sock"):
        assert not (tmp_path / name).exists()


@pytest.mark.parametrize("gpu", range(8))
def test_wait_rechecks_free_memory_on_selected_gpu(monkeypatch, gpu):
    minimum = session.START_FREE_MIB
    samples = [str(x) for x in (minimum-1, minimum, minimum+1, 5254,
                                 minimum, minimum+1, minimum+2)]
    read = Mock(side_effect=samples)
    sleep = Mock()
    monkeypatch.setattr(session.subprocess, "check_output", read)
    monkeypatch.setattr(session.time, "sleep", sleep)
    assert session.wait_for_gpu(gpu) == gpu
    assert read.call_count == 7
    assert [c.args for c in sleep.call_args_list] == [(5,)] * 6
    for call in read.call_args_list:
        assert call.args[0][:4] == ["nvidia-smi", "-i", str(gpu), "--query-gpu=memory.free"]


def test_auto_only_counts_uninterrupted_samples_per_card(monkeypatch, tmp_path):
    samples = [
        "0, 24000\n4, 1000\n7, 17000",
        "0, 24000\n4, 13000\n7, N/A",
        "0, 5000\n4, 12000\n7, 24000",
        "4, 11264\n7, 24000",
    ]
    read = Mock(side_effect=[s + "\n8, 25000" for s in samples])
    monkeypatch.setattr(session.subprocess, "check_output", read)
    monkeypatch.setattr(session.time, "sleep", Mock())
    status = tmp_path / "gpu-status"
    assert session.wait_for_gpu("auto", 10, status) == 4
    assert read.call_count == 4
    assert all(call.args[0] == ["nvidia-smi", "--query-gpu=index,memory.free",
                                "--format=csv,noheader,nounits"] for call in read.call_args_list)
    assert "4=12000" in status.read_text()


def test_auto_prefers_most_free_then_lowest_index_and_resets_on_error(monkeypatch):
    sample = "4, 16000\n0, 14000\n2, 16000"
    read = Mock(side_effect=[sample, sample, session.subprocess.TimeoutExpired("nvidia-smi", 10),
                             sample, sample, sample])
    monkeypatch.setattr(session.subprocess, "check_output", read)
    monkeypatch.setattr(session.time, "sleep", Mock())
    assert session.wait_for_gpu("auto") == 2
    assert read.call_count == 6


def test_long_wait_restarts_after_a_short_gap(monkeypatch):
    read = Mock(side_effect=["24073"] * 12 + ["5250"] + ["15273"] * 13)
    monkeypatch.setattr(session.subprocess, "check_output", read)
    monkeypatch.setattr(session.time, "sleep", Mock())
    session.wait_for_gpu(7, stable_seconds=60)
    assert read.call_count == 26


@pytest.mark.parametrize("value", ["N/A", "10000\n12000", ""])
def test_bad_memory_result_never_starts_simulation(monkeypatch, value):
    monkeypatch.setattr(session.subprocess, "check_output", Mock(return_value=value))
    with pytest.raises(SystemExit, match="Cannot read GPU 7"):
        session.wait_for_gpu(7)


def test_stop_during_wait(monkeypatch):
    monkeypatch.setattr(session, "stopping", False)
    monkeypatch.setattr(session.subprocess, "check_output", Mock(return_value="1024"))
    monkeypatch.setattr(session.time, "sleep", lambda _: session.stop())
    with pytest.raises(SystemExit, match="Cancelled"):
        session.wait_for_gpu(2)


@pytest.mark.parametrize("retry", [False, True])
def test_auto_pins_one_gpu_before_web_and_handles_startup_oom(monkeypatch, tmp_path, retry):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/app.js").touch()
    monkeypatch.setattr(session, "ROOT", tmp_path)
    monkeypatch.setattr(session, "ACTIVE", tmp_path / "owner.json")
    monkeypatch.setattr(session, "stopping", False)
    monkeypatch.setenv("CAPX_CHROMIUM", __file__)
    monkeypatch.setattr(session.tempfile, "mkdtemp", Mock(return_value=str(runtime)))
    monkeypatch.setattr(session.os, "umask", Mock())
    monkeypatch.setattr(session.signal, "signal", Mock())
    monkeypatch.setattr(session, "check_ports", Mock())
    monkeypatch.setattr(session, "show_url", Mock())
    verify = Mock()
    monkeypatch.setattr(session, "verify_gpu", verify)
    candidates = [7, 0] if retry else [4]
    selected = candidates[-1]
    wait = Mock(side_effect=candidates)
    monkeypatch.setattr(session, "wait_for_gpu", wait)
    launches = []

    def spawn(command, log, env):
        opts = json.loads(session.ACTIVE.read_text())
        assert opts == json.loads((runtime / "session.json").read_text())
        assert opts["gpu_request"] == "auto" and opts["tactile_mode"] == "features"
        assert not (runtime / "waiting-gpu").exists()
        if log.name == "server.log":
            assert command[-1] == str(opts["gpu"])
            launches.append(opts["gpu"])
            log.write_text("CUDA error: out of memory" if retry and len(launches) == 1 else "")
        else:
            assert opts["gpu"] == selected
            launches.append("web")
        child = Mock(pid=len(launches))
        child.poll.return_value = 1 if retry and child.pid == 1 else None
        return child

    def ready(child, port, path, *args):
        if child.poll() is not None:
            raise SystemExit("Service exited")
        if path == "/api/v1/state":
            session.stop()

    monkeypatch.setattr(session, "spawn", spawn)
    monkeypatch.setattr(session, "ready", ready)
    session.start(SimpleNamespace(gpu="auto", wait_gpu=False, gpu_stable_seconds=60, seed=44014,
                                  port=8120, web=8765, vision_only=False, tactile="features",
                                  native_render=False, skillopt_kit=False))
    assert launches == [*candidates, "web"]
    assert wait.call_count == len(candidates)
    verify.assert_called_once_with(runtime, len(candidates), selected)
    assert (runtime / "server.oom-gpu7-1.log").exists() == retry
    assert not session.ACTIVE.exists()


@pytest.mark.parametrize("gpu", range(8))
def test_verify_gpu_checks_both_cuda_and_renderer(tmp_path, monkeypatch, gpu):
    other = 7 if gpu == 2 else 2
    (tmp_path / "gpu.uuid").write_text("GPU-test")
    log = tmp_path / "server.log"
    renderer = f"| {gpu} | NVIDIA GeForce RTX 4090 | Yes: 0 |\nrenderer={gpu} cuda_count=1\n"
    log.write_text(renderer)
    query = Mock(return_value="123, GPU-test\n456, GPU-other\n")
    monkeypatch.setattr(session.subprocess, "check_output", query)
    session.verify_gpu(tmp_path, 123, gpu)
    with pytest.raises(SystemExit, match="isolation check failed"):
        session.verify_gpu(tmp_path, 456, gpu)
    log.write_text(renderer + f"| {other} | NVIDIA GeForce RTX 4090 | Yes: 1 |\n")
    with pytest.raises(SystemExit, match="isolation check failed"):
        session.verify_gpu(tmp_path, 123, gpu)
