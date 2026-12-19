"""Dedicated single-GPU entry point. No changes to the experiment checkout."""
import hmac
import os
from pathlib import Path

from fastapi.responses import JSONResponse
from capx.serving import launch_univtac_server as server
from isaaclab import app as lab
from backend.tasks import TASKS, scene_names
from headless import check_attachments, native_verdict, pin_single_gpu, with_fine_opening, with_scene_queries
from vision import VisionTap

runtime = Path(os.environ["VISION_RUNTIME"])
secret = (runtime / "internal.key").read_text().strip()
tap = VisionTap(server, str(runtime / "rgb.sock"))
base_init = server.init_task


class HeadlessLauncher(lab.AppLauncher):
    def _resolve_device_settings(self, launcher_args):
        super()._resolve_device_settings(launcher_args)
        pin_single_gpu(launcher_args, os.environ.get("CAPX_RENDER_GPU"))

    def __init__(self, args, **kwargs):
        # SkillOpt.main forces livestream=2 for non-piano tasks. Its GPU
        # pinning subclass still derives from this class, within this process.
        args.livestream = 0
        args.headless = True
        if os.environ.get("VISION_SKILLOPT_KIT") == "1":
            # Match the camera kit and viewport used by the original run
            # while keeping Kit's livestream server disabled.
            args.experience = "isaaclab.python.rendering.kit"
            args.video = True
        super().__init__(args, **kwargs)
        import torch
        print(f"renderer={os.environ['CAPX_RENDER_GPU']} cuda_count={torch.cuda.device_count()}", flush=True)


def init_task(*args, **kwargs):
    base_init(*args, **kwargs)
    if server._TASK_NAME not in TASKS:
        raise RuntimeError("Unsupported task")
    print("TacEx attachment counts", check_attachments(server._TASK))
    arm = server._TASK._robot_manager
    if server._TASK_NAME != "blind_pick_balls":
        arm.plan_gripper = with_fine_opening(arm)
    tap.attach()
    if os.environ.get("VISION_TRACE_PHYSICS") == "1":
        from physics_trace import attach
        attach(server, runtime)


@server.app.middleware("http")
async def private(request, call_next):
    if not hmac.compare_digest(request.headers.get("x-sim-key", "").encode(), secret.encode()):
        return JSONResponse({"error": "private"}, status_code=403)
    if os.getenv("VISION_ALLOW_GEOMETRY") == "1" and request.method == "GET":
        query = request.query_params
        if (request.url.path in ("/object_pose", "/grasp_pose") and query.get("object_name") in
                scene_names(server._TASK_NAME, request.url.path == "/grasp_pose")):
            return await call_next(request)
    if request.url.path == "/rotate_gripper" and server._TASK_NAME == "bulb_tightening":
        return await call_next(request)
    if request.url.path not in {"/health", "/reset", "/move", "/move_delta", "/gripper",
                                "/vision/score", "/vision/sync"}:
        return JSONResponse({"error": "not available"}, status_code=404)
    return await call_next(request)


@server.app.post("/vision/score")
def score():
    return server._run_on_main(native_verdict, server._TASK, server._TASK_NAME, timeout=160)


@server.app.post("/vision/sync")
def sync():
    task = server._TASK
    request = None
    if server._TASK_NAME == "tension_strap":
        request = {"force_time_sequence": list(map(float, task.params["force_time_sequence"])),
                   "tolerance_N": float(task.tolerance)}
    elif server._TASK_NAME == "blind_pick_balls":
        from env.tasks.blind_pick_balls import BOX_CENTER, BOX_SIZE, BOWL_CENTER, RIM_Z
        request = {"box_center_m": BOX_CENTER.tolist(), "box_size_m": BOX_SIZE.tolist(),
                   "bowl_center_m": BOWL_CENTER.tolist(), "rim_z_m": float(RIM_Z)}
    return {"seq": server._run_on_main(tap.sync, timeout=30), "pid": os.getpid(), "request": request,
            "task": server._TASK_NAME, "limit": int(task.cfg.step_lim)}


if __name__ == "__main__":
    server._apply_task_config = with_scene_queries(server._apply_task_config)
    server.init_task = init_task
    lab.AppLauncher = HeadlessLauncher
    server.main()
