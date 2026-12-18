"""Dedicated single-GPU entry point. No changes to the experiment checkout."""
import hmac
import os
from pathlib import Path

from fastapi.responses import JSONResponse
from capx.serving import launch_univtac_server as server
from isaaclab import app as lab
from headless import check_attachments, with_fine_opening, with_scene_queries
from vision import VisionTap

runtime = Path(os.environ["VISION_RUNTIME"])
secret = (runtime / "internal.key").read_text().strip()
tap = VisionTap(server, str(runtime / "rgb.sock"))
base_init = server.init_task


class HeadlessLauncher(lab.AppLauncher):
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


def init_task(*args, **kwargs):
    base_init(*args, **kwargs)
    if server._TASK_NAME != "weight_classify":
        raise RuntimeError("Unsupported task")
    print("TacEx attachment counts", check_attachments(server._TASK))
    arm = server._TASK._robot_manager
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
        if ((request.url.path == "/object_pose" and query.get("object_name") in
             ("block", "blue_plate", "yellow_plate")) or
                (request.url.path == "/grasp_pose" and query.get("object_name") == "block")):
            return await call_next(request)
    if request.url.path not in {"/health", "/reset", "/move", "/move_delta", "/gripper",
                                "/check_success", "/vision/sync"}:
        return JSONResponse({"error": "not available"}, status_code=404)
    return await call_next(request)


@server.app.post("/vision/sync")
def sync():
    return {"seq": server._run_on_main(tap.sync, timeout=30), "pid": os.getpid(),
            "task": server._TASK_NAME, "limit": int(server._TASK.cfg.step_lim)}


if __name__ == "__main__":
    server._apply_task_config = with_scene_queries(server._apply_task_config)
    server.init_task = init_task
    lab.AppLauncher = HeadlessLauncher
    server.main()
