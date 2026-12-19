"""Local operator API. Publish only the configured operator view."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import struct
import time

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from backend.actions.controller import Conflict, Controller
from backend.tasks import LABELS, task_config
from backend.adapters.capx import CapX
from backend.cameras.tactile import pad_images
from backend.recorder.episode import BASE


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    episode_id: str = Field(max_length=80)
    frame_seq: int | None = None


class Command(Wire):
    command_id: str = Field(min_length=1, max_length=80)


class NumericPlan(Wire):
    frame_seq: int
    action: str
    params: dict[str, str | float | int | bool | list[float]] = Field(default_factory=dict)


class Motion(Command):
    action: str
    params: dict[str, str | float | int | bool | list[float]] = Field(default_factory=dict)


class SceneQuery(Wire):
    frame_seq: int
    object_name: str = Field(min_length=1, max_length=32)


class Reset(Command):
    seed: int = Field(ge=0, lt=2**32)


class Switch(Reset):
    frame_seq: int
    task: str
    tactile_mode: str


class Target(Wire):
    frame_seq: int
    camera: str = "head"
    x: int = 0
    y: int = 0
    clear: bool = False


def same_origin(headers):
    host = headers.get("host", "")
    if host.split(":")[0] not in ("localhost", "127.0.0.1", "testserver"):
        return False
    return headers.get("origin", "http://" + host) == "http://" + host


def pack(state, frame):
    meta = json.dumps(state, allow_nan=False, separators=(",", ":")).encode()
    cameras = {k:frame["cameras"][k] for k in state["frame"]["cameras"]}
    head = cameras.get("head", {}).get("jpeg", b"")
    return b"".join((struct.pack("!II", len(meta), len(head)), meta, head,
                     cameras.get("wrist", {}).get("jpeg", b""),
                     *(image for _, image in pad_images(state, frame))))


def create_app(ctrl, key, enqueue=None):
    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            # Uvicorn can re-raise SIGTERM before run() returns.
            ctrl.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    active = None
    assets = {"/": "index.html", "/index.html": "index.html", "/app.js": "app.js", "/style.css": "style.css"}

    @app.middleware("http")
    async def auth(request: Request, next_handler):
        if not same_origin(request.headers):
            return JSONResponse({"detail": "Loopback only"}, 403)
        if request.url.path in assets:
            response = FileResponse(BASE / "frontend" / assets[request.url.path])
        elif not secrets.compare_digest(request.headers.get("authorization", "").encode(), ("Bearer " + key).encode()):
            return JSONResponse({"detail": "Session key required"}, 401)
        elif (request.method == "POST" and active is not None and
              request.headers.get("x-controller") != active):
            return JSONResponse({"detail": "Browser has control"}, 409)
        elif request.method == "POST" and request.headers.get("x-controller") and not active:
            return JSONResponse({"detail": "Reconnect before moving"}, 409)
        else:
            response = await next_handler(request)
        response.headers.update({"Cache-Control":"no-store", "X-Frame-Options": "DENY",
                                 "Referrer-Policy":"no-referrer",
                                 "Content-Security-Policy":"default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; frame-ancestors 'none'"})
        return response

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)[:120]}, 422)

    @app.get("/api/v1/state")
    def state():
        return ctrl.status()

    @app.get("/api/v1/capabilities")
    def capabilities():
        cfg = ctrl.cfg
        info = {k: cfg[k] for k in ("task", "label", "cameras", "actions", "steps_mm", "angles_deg",
                                    "hover_m", "centre_min_m", "centre_max_m", "gripper",
                                    "gel_far_plane_mm", "close_depths_mm")}
        return dict(info, geometry_available=ctrl.allow_geometry, tactile_mode=ctrl.tactile_mode,
                    objects=ctrl.objects, grasps=ctrl.grasps, tasks=LABELS)

    @app.get("/api/v1/ee_pose")
    def ee_pose():
        with ctrl.lock:
            return {"episode_id": ctrl.episode, "frame_seq": ctrl.frame["seq"],
                    **{k: ctrl.frame[k] for k in ("position", "quaternion_wxyz", "centre", "grip")}}

    @app.post("/api/v1/object_pose")
    def object_pose(req: SceneQuery):
        return ctrl.lookup(req.model_dump(), grasp=False)

    @app.post("/api/v1/grasp_pose")
    def grasp_pose(req: SceneQuery):
        return ctrl.lookup(req.model_dump(), grasp=True)

    @app.post("/api/v1/plan")
    def plan(req: NumericPlan):
        return ctrl.plan(req.model_dump())

    @app.post("/api/v1/preview")
    def preview(req: Target):
        return ctrl.preview(req.model_dump())

    @app.post("/api/v1/actions", status_code=202)
    def action(req: Motion):
        return ctrl.submit(req.model_dump(exclude_none=True))

    @app.get("/api/v1/actions/{cmd}")
    def receipt(cmd: str):
        with ctrl.lock:
            item = ctrl.receipts.get(cmd)
            return item[1].copy() if item else JSONResponse({"detail": "No such command"}, 404)

    @app.post("/api/v1/reset", status_code=202)
    def reset(req: Reset):
        return ctrl.submit(req.model_dump(exclude_none=True), "reset")

    @app.post("/api/v1/switch", status_code=202)
    def switch(req: Switch):
        return ctrl.switch(req.model_dump(), enqueue)

    @app.post("/api/v1/finish", status_code=202)
    def finish(req: Command):
        return ctrl.submit(req.model_dump(exclude_none=True), "finish")

    @app.post("/api/v1/reconcile", status_code=202)
    def reconcile(req: Command):
        return ctrl.submit(req.model_dump(exclude_none=True), "reconcile")

    @app.websocket("/api/v1/stream")
    async def stream(ws: WebSocket):
        nonlocal active
        if not same_origin(ws.headers):
            return await ws.close(1008)
        await ws.accept()
        session = secrets.token_hex(16)
        try:
            token = await asyncio.wait_for(ws.receive_text(), 4)
            if not secrets.compare_digest(token.encode(), key.encode()):
                return await ws.close(4401)
            if active is not None:
                return await ws.close(4409)
            active = session
            await ws.send_json({"controller": session})
            last, ping = None, 0.
            while True:
                with ctrl.lock:
                    tag = (ctrl.revision, ctrl.sim.stream.connected)
                    if last != tag:
                        state, frame = ctrl.status(), ctrl.frame
                if last != tag:
                    await ws.send_bytes(pack(state, frame))
                    last, ping = tag, time.monotonic()
                elif time.monotonic() - ping > 1.5:
                    await ws.send_text("{}")
                    ping = time.monotonic()
                try:
                    event = await asyncio.wait_for(ws.receive_json(), timeout=.09)
                    if isinstance(event, dict):
                        ctrl.update_view(event)
                except asyncio.TimeoutError:
                    pass
        except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, OSError):
            pass
        finally:
            if active == session:
                active = None
    return app


def main():
    runtime = Path(os.environ["VISION_RUNTIME"])
    opts = json.loads((runtime / "session.json").read_text())
    cfg = task_config(opts["task"])
    sim = CapX(runtime, opts["port"], cfg["task"], lambda f: ctrl.on_frame(f))
    ctrl = Controller(cfg, sim, BASE / "runs", gpu=opts["gpu"],
                      allow_geometry=opts.get("allow_geometry", False),
                      tactile_mode=opts.get("tactile_mode", "off"))
    ctrl.start(opts["seed"])
    def enqueue(options):
        tmp = runtime / "switch.tmp"
        tmp.write_text(json.dumps(options))
        tmp.replace(runtime / "switch.json")

    api = create_app(ctrl, (runtime / "web.key").read_text().strip(), enqueue)
    try:
        uvicorn.run(api, host="127.0.0.1", port=opts["web"], access_log=False,
                    ws_max_size=4096, ws_per_message_deflate=False, log_level="warning")
    finally:
        ctrl.close()


if __name__ == "__main__":
    main()
