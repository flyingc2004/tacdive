"""Local Isaac Lab setup for the headless operator console."""
from functools import wraps


def pin_single_gpu(launcher_args, physical_gpu):
    """Vulkan uses a physical index; CUDA sees only the selected UUID as cuda:0."""
    if not str(physical_gpu).isdecimal() or not 0 <= int(physical_gpu) <= 7:
        raise ValueError("CAPX_RENDER_GPU must be a physical GPU index in 0-7")
    launcher_args.update(active_gpu=int(physical_gpu), physics_gpu=0, multi_gpu=False)


def with_scene_queries(apply_config):
    @wraps(apply_config)
    def configure(env_cfg, task_config):
        result = apply_config(env_cfg, task_config)
        # TacEx uses PhysX sphere sweeps to locate the gel nodes that bind
        # to each fingertip. Isaac Lab only enables those queries by default
        # when it detects a GUI (including Kit livestream).
        env_cfg.sim.enable_scene_query_support = True
        return result

    return configure


def check_attachments(task):
    pads = getattr(task._tactile_manager, "tactiles", None)
    if pads is None:
        pads = {s.name:s for s in task.task.physics.sensors}
    counts = {name: len(tactile.attachment.attachment_points_idx) for name, tactile in pads.items()}
    if len(counts) != 2 or not all(counts.values()):
        raise RuntimeError(f"Missing TacEx fingertip attachments: {counts}")
    return counts


def native_verdict(task, name):
    """Run on the Kit thread. The legacy HTTP score route also returns False on exceptions."""
    import numpy as np
    if name == "tension_strap":
        task.finish_episode()
    flag = task.check_success()
    if not isinstance(flag, (bool, np.bool_)):
        raise ValueError("No native boolean verdict")
    return {"completed": bool(flag), "verified": True}


def with_fine_opening(arm):
    """Keep the native step count, but let a single position sample reach its goal."""
    native = arm.plan_gripper

    def plan(pos, type="percent"):
        path = native(pos, type=type)
        # torch.linspace(start, end, 1) only emits start. This affects small
        # position trims (<~1.28 percentage points). Adaptive close uses a
        # separate servo and never calls this position planner.
        if type == "percent" and path["num_steps"] == 1:
            path["position"][0] = arm.gripper_percent2qpos(pos)
        return path

    return plan
