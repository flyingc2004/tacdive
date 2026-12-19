from types import SimpleNamespace

import pytest

from simulator.headless import check_attachments, pin_single_gpu, with_fine_opening, with_scene_queries


def test_single_gpu_uses_physical_renderer_and_visible_cuda_device():
    args = dict(active_gpu=0, physics_gpu=2, multi_gpu=True)
    pin_single_gpu(args, "2")
    assert args == dict(active_gpu=2, physics_gpu=0, multi_gpu=False)


@pytest.mark.parametrize("gpu", [None, "auto", "-1", "8", "cuda:0"])
def test_single_gpu_requires_supported_physical_index(gpu):
    with pytest.raises(ValueError, match="CAPX_RENDER_GPU"):
        pin_single_gpu({}, gpu)


def test_scene_queries_enabled_before_task_construction():
    cfg = SimpleNamespace(sim=SimpleNamespace(enable_scene_query_support=False))
    called = []

    def apply_config(env_cfg, task_config):
        called.append(task_config)
        env_cfg.sim.enable_scene_query_support = False
        return "ok"

    assert with_scene_queries(apply_config)(cfg, {"name": "weight_classify"}) == "ok"
    assert called == [{"name": "weight_classify"}]
    assert cfg.sim.enable_scene_query_support is True


def task_with_pads(*counts):
    sensors = {str(i): SimpleNamespace(attachment=SimpleNamespace(attachment_points_idx=range(n)))
               for i, n in enumerate(counts)}
    return SimpleNamespace(_tactile_manager=SimpleNamespace(tactiles=sensors))


@pytest.mark.parametrize("counts", [(), (83,), (83, 0), (0, 83), (0, 0)])
def test_missing_gel_pad_prevents_startup(counts):
    with pytest.raises(RuntimeError, match="Missing TacEx"):
        check_attachments(task_with_pads(*counts))


def test_both_pads_present():
    assert check_attachments(task_with_pads(83, 83)) == {"0": 83, "1": 83}


@pytest.mark.parametrize("n,kind", [(0,"percent"), (1,"percent"), (1,"qpos"), (3,"percent")])
def test_single_sample_opening_targets_endpoint(n,kind):
    arm = SimpleNamespace(plan_gripper=lambda pos,type:dict(num_steps=n,position=[.01443]*n),
                          gripper_percent2qpos=lambda pos:.039*pos)
    path = with_fine_opening(arm)(.36,type=kind)
    assert path["num_steps"]==n
    assert path["position"]==([.039*.36] if n==1 and kind=="percent" else [.01443]*n)
