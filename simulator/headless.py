"""Local Isaac Lab setup for a headless weight_classify task."""
from functools import wraps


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
    counts = {name: len(tactile.attachment.attachment_points_idx)
              for name, tactile in task._tactile_manager.tactiles.items()}
    if len(counts) != 2 or not all(counts.values()):
        raise RuntimeError(f"Missing TacEx fingertip attachments: {counts}")
    return counts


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
