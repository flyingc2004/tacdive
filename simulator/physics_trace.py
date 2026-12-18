"""Opt-in, private, post-hoc diagnostics for the weight_classify simulator.

Never call additional renders, refresh a sensor, or publish this file in the GUI.
The only measured depth is the existing controller's own reading.
"""
from functools import wraps
import json
import time


def attach(server, runtime):
    from uipc import builtin

    task = server._TASK
    arm, sensor = task._robot_manager, task._tactile_manager
    robot = arm.robot
    fp = (runtime / "physics.private.jsonl").open("x", buffering=1)

    def log(event, **data):
        fp.write(json.dumps(dict(event=event, step=int(task.step_count), **data)) + "\n")

    log("config", arm_ids=list(map(int, arm._arm_ids)), fingers=list(map(int, arm._gripper_ids)),
        dt=float(task.physics_dt), decimation=int(task.cfg.decimation),
        render_every=int(task.cfg.render_frequency), open=float(arm.gripper_open_qpos))
    pending = {}
    enabled = False

    def dispatch(fn, name):
        @wraps(fn)
        def run(*args, **kwargs):
            nonlocal enabled
            enabled = name != "reset"
            pending.clear()
            log("begin", op=name)
            try:
                return fn(*args, **kwargs)
            finally:
                enabled = False
                log("end", op=name)
        return run

    for name in ("reset", "move", "move_delta", "gripper"):
        attr = "_sim_" + name
        setattr(server, attr, dispatch(getattr(server, attr), name))

    def watch_command(fn, group):
        @wraps(fn)
        def apply(*args, **kwargs):
            result = fn(*args, **kwargs)
            if enabled:
                pending.setdefault("set", []).append(group)
            return result
        return apply

    arm.set_arm = watch_command(arm.set_arm, "arm")
    arm.set_gripper = watch_command(arm.set_gripper, "gripper")
    get_q = arm.get_gripper_qpos
    get_depth = sensor.get_min_depth
    render = task._update_render
    step = task._step

    def read_position():
        q = get_q()
        if enabled:
            # get_dof_positions() reuses the same tensor as Isaac Lab's
            # cache. A new query here would change the servo's next read.
            log("joint_read", q=float(q), last_render=int(task.last_render))
        return q

    def read_depth():
        depth = get_depth()
        if enabled:
            pending["depth_mm"] = depth.detach().cpu().flatten().tolist()
        return depth

    def timed_render(*args, **kwargs):
        start = time.monotonic()
        result = render(*args, **kwargs)
        if enabled:
            log("render", seconds=time.monotonic() - start)
        return result

    def geometry():
        block = task.block
        geo = block.geo_slot_list[0].geometry()
        data = dict(block_xyz=block.get_pose().p.tolist())
        for name in ("is_constrained", "is_fixed"):
            prop = geo.instances().find(getattr(builtin, name))
            if prop is not None:
                data[name] = int(prop.view().reshape(-1)[0])
        pads = []
        for obj in task.uipc_sim.uipc_objects:
            if hasattr(obj, "actor_type"):
                continue
            points = obj.geo_slot_list[0].geometry().positions().view().reshape(-1, 3)
            pads.append([points.min(axis=0).tolist(), points.max(axis=0).tolist()])
        data["pads"] = pads
        return data

    def trace_step(*args, **kwargs):
        if not enabled:
            return step(*args, **kwargs)
        sample = pending.copy()
        pending.clear()
        start = time.monotonic()
        result = step(*args, **kwargs)
        sample["seconds"] = time.monotonic() - start
        sample["target"] = robot.data.joint_pos_target[0].detach().cpu().tolist()
        sample["velocity"] = robot.data.joint_vel_target[0].detach().cpu().tolist()
        try:
            sample.update(geometry())
        except Exception as exc:
            sample["geometry_error"] = str(exc)
        log("step", **sample)
        return result

    arm.get_gripper_qpos = read_position
    sensor.get_min_depth = read_depth
    task._update_render = timed_render
    task._step = trace_step
