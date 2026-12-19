"""Single writer for the robot. A lost HTTP response never reissues a motion."""
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

import numpy as np

from backend.actions.geometry import centre_at, delta_target, motion_plan, preview_point, quat, scene_pose
from backend.cameras.stream import public_frame
from backend.cameras.tactile import MODES
from backend.recorder.episode import Episode
from backend.tasks import CLASSIFIERS, LABELS, TASKS, scene_names

log = logging.getLogger(__name__)
ID = re.compile(r"[a-zA-Z0-9_-]{1,80}")
NUMERIC_FIELDS = {"px", "py", "pz", "qw", "qx", "qy", "qz", "approach",
                  "dx", "dy", "dz", "drx", "dry", "drz", "opening", "threshold",
                  "turn", "turnSteps", "feed"}


class Conflict(Exception):
    pass


class Controller:
    def __init__(self, cfg, adapter, run_root, writer=Episode, *, gpu, allow_geometry=False,
                 tactile_mode="off"):
        if tactile_mode not in MODES:
            raise ValueError("Unknown tactile display mode")
        self.tactile_mode = tactile_mode
        self.gpu = gpu
        self.allow_geometry = allow_geometry and bool(scene_names(cfg["task"]))
        self.cfg, self.sim = cfg, adapter
        self.root, self.writer = Path(run_root), writer
        self.lock = threading.RLock()
        self.receipts = {}
        self.episode = self.frame = self.pick = self.pending = self.record = None
        self.state = "INITIALIZING"
        self.history = []
        self.revision = 0
        self.note = ""
        self.commands = 0
        self.view = {"primary": "head", "step": 5, "angle": 5,
                     "depth": cfg["gripper"]["force_threshold"]}

    @property
    def objects(self):
        return scene_names(self.cfg["task"]) if self.allow_geometry else ()

    @property
    def grasps(self):
        return scene_names(self.cfg["task"], True) if self.allow_geometry else ()

    def start(self, seed):
        self.sim.check()
        self.sim.stream.start()
        frame = self.sim.sync()
        with self.lock:
            self.begin(seed, frame)

    def begin(self, seed, frame):
        if self.tactile_mode != "off":
            # Catch an incompatible simulator before accepting an experimental run.
            pads = public_frame(frame, self.tactile_mode)["tactile"]
            if any(not p["png_bytes"] or None in p.values() for p in pads.values()):
                raise RuntimeError("Incomplete initial GelSight frame for " + self.tactile_mode)
        self.episode = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(4)
        self.frame, self.seed, self.start_step = frame, seed, frame["step"]
        self.physics_origin = frame.get("physics_step")
        self.time_origin = frame.get("time_seconds")
        self.action_requests = self.ui_interactions = 0
        self.start_time = time.monotonic()
        self.state, self.pick, self.pending, self.note = "READY", None, None, ""
        self.commands = 0
        self.history = []
        self.geometry, self.geometry_used = None, False
        self.view.pop("form", None)
        self.view["panel"] = "move"
        self.record = self.writer(self.root / self.episode, {
            "episode_id": self.episode, "seed": seed, "gpu": self.gpu, "task": self.cfg["task"],
            "geometry_available": self.allow_geometry, "tactile_mode": self.tactile_mode,
            "settings": self.cfg, "dt": frame["dt"], "render_stride": frame["stride"],
            "request": getattr(self.sim, "request", None), "physics_start": self.physics_origin,
            "start_step": self.start_step, "step_limit": self.sim.limit,
            "video": "10 fps, gaps above two seconds shortened",
        })
        self.changed()

    def status(self):
        with self.lock:
            public = public_frame(self.frame, self.tactile_mode)
            public["cameras"] = {k:v for k,v in public["cameras"].items() if k in self.cfg["cameras"]}
            step, stamp = self.frame.get("physics_step"), self.frame.get("time_seconds")
            elapsed = (stamp - self.time_origin if stamp is not None and self.time_origin is not None
                       else (self.frame["step"]-self.start_step)*self.frame["dt"])
            return {
                "tasks": LABELS, "goal": TASKS[self.cfg["task"]][1],
                "objects": self.objects, "grasps": self.grasps, "request": getattr(self.sim, "request", None),
                "episode_id": self.episode, "task": self.cfg["task"], "seed": self.seed, "gpu": self.gpu,
                "status": self.state, "revision": self.revision, "note": self.note,
                "connected": self.sim.stream.connected, "command_count": self.commands,
                "tactile_mode": self.tactile_mode,
                "frame": public, "preview": self.pick,
                "geometry_available": self.allow_geometry, "geometry_used": self.geometry_used,
                "geometry": self.geometry,
                "action_requests": self.action_requests, "ui_interactions": self.ui_interactions,
                "physics_steps": step-self.physics_origin if step is not None and self.physics_origin is not None else None,
                "sim_time_s": round(elapsed, 4),
                "pending": self.pending, "history": self.history[-6:][::-1],
                "view": self.view.copy()
            }

    def changed(self, force=True):
        self.revision += 1
        if self.record:
            self.record.frame(self.status(), self.frame, force)

    def on_frame(self, frame):
        with self.lock:
            if self.state in ("EXECUTING", "VERIFYING") and frame["seq"] > self.frame["seq"]:
                self.frame = frame
                self.changed(False)

    def check_frame(self, args):
        if args.get("episode_id") != self.episode:
            raise Conflict("Episode changed")
        if self.state != "READY" or not self.sim.stream.connected:
            raise Conflict("Robot not ready")
        if "frame_seq" in args and args["frame_seq"] != self.frame["seq"]:
            raise Conflict("Frame changed")

    def preview(self, args):
        with self.lock:
            self.check_frame(args)
            if not args.get("clear") and args["camera"] not in self.cfg["cameras"]:
                raise ValueError("Camera unavailable")
            if args.get("frame_seq") != self.frame["seq"]:
                raise Conflict("Frame changed")
            self.pick = None
            try:
                if not args.get("clear"):
                    self.pick = dict(preview_point(self.frame, self.cfg, args["camera"], args["x"], args["y"]),
                                     id=secrets.token_hex(12))
                return self.pick
            finally:
                self.changed()

    def lookup(self, args, grasp):
        with self.lock:
            self.check_frame(args)
            name = args["object_name"]
            if not self.allow_geometry:
                raise Conflict("Geometry disabled for this session")
            if name not in (self.grasps if grasp else self.objects):
                raise ValueError("Unsupported object for this query")
            frame = self.frame
        # No motion or physics steps. Do not block the stream on a slow query.
        try:
            raw = self.sim.lookup(name, grasp)
        except Exception as exc:
            raise ValueError("Geometry unavailable. Check the scene and try again") from exc
        result = scene_pose(frame, name, grasp, raw)
        with self.lock:
            self.check_frame(args)
            self.geometry = result
            self.geometry_used = True
            self.changed()
            return result

    def plan(self, args):
        """Validate a numeric command with the same frame and limits as submit()."""
        with self.lock:
            self.check_frame(args)
            name, params = args["action"], args["params"]
            if name not in {"goto_pose", "move_delta", "open_gripper", "close_gripper", "rotate_gripper"}:
                raise ValueError("Unsupported numeric command")
            route, body = motion_plan(name, params, self.frame, self.cfg, None)[0]
            result = {"frame_seq": self.frame["seq"], "action": name, "params": params}
            if route == "/move":
                q = quat(body["quaternion_wxyz"])
                result["flange"] = body["position"]
                result["centre"] = centre_at(self.frame, body["position"], q).tolist()
            elif route == "/move_delta":
                p, q = delta_target(self.frame, body)
                result["flange"] = p.tolist()
                result["centre"] = centre_at(self.frame, p, q).tolist()
            return result

    def update_view(self, args):
        with self.lock:
            if "interaction" in args:
                if (args["interaction"] is True and args.get("episode_id") == self.episode
                        and not self.record.closed):
                    self.ui_interactions += 1
                return
            depth = args.get("depth", self.view["depth"])
            panel = args.get("panel", "move")
            if panel in ("jog", "delta"):
                panel = "move"
            if (args.get("primary") in (self.cfg["cameras"] or ["head"]) and args.get("step") in self.cfg["steps_mm"]
                    and args.get("angle") in self.cfg["angles_deg"]
                    and depth in self.cfg["close_depths_mm"] and (panel in ("move", "pose", "grip")
                    or (panel == "turn" and self.cfg["task"] == "bulb_tightening"))):
                form = args.get("form", {})
                if not isinstance(form, dict):
                    return
                saved = {k:v for k,v in form.items() if k in NUMERIC_FIELDS
                         and type(v) in (float, int) and -10000 <= v <= 10000}
                for k, choices in (("reference", ("flange", "centre")), ("coord", ("world", "ee")),
                                   ("object", scene_names(self.cfg["task"]))):
                    if form.get(k) in choices:
                        saved[k] = form[k]
                self.view = {"primary": args["primary"], "step": args["step"],
                             "angle": args["angle"], "depth": depth, "panel": panel, "form": saved}
                self.changed()

    def switch(self, args, enqueue):
        """Only the session owner may replace Kit. Never reset across a live motion."""
        with self.lock:
            task, mode, seed = args["task"], args["tactile_mode"], args["seed"]
            if (task not in TASKS or mode not in MODES or not ID.fullmatch(args["command_id"])
                    or type(seed) is not int or not 0 <= seed < 2**32):
                raise ValueError("Invalid session options")
            if (args["episode_id"] != self.episode or args["frame_seq"] != self.frame["seq"]
                    or self.state not in ("READY", "FINISHED") or not self.sim.stream.connected):
                raise Conflict("Episode changed or busy")
            if task == self.cfg["task"] and mode == self.tactile_mode and task in CLASSIFIERS:
                return self.submit({k: args[k] for k in ("episode_id", "frame_seq", "command_id", "seed")}, "reset")
            if enqueue is None:
                raise Conflict("No session owner")
            prior, self.state = self.state, "SWITCHING"
            try:
                enqueue(dict(task=task, seed=seed, tactile_mode=mode))
            except Exception:
                self.state = prior
                raise
            self.changed()
            self.finalize("switched")
            return {"status": self.state, "command_id": args["command_id"]}

    def submit(self, args, special=None):
        cmd = args["command_id"]
        key = (special, json.dumps(args, sort_keys=True, allow_nan=False))
        if not isinstance(cmd, str) or not ID.fullmatch(cmd):
            raise ValueError("Invalid command id")
        with self.lock:
            if cmd in self.receipts:
                prior, receipt = self.receipts[cmd]
                if prior != key:
                    raise Conflict("Command id already used")
                return receipt.copy()
            if special == "reset":
                if args.get("episode_id") != self.episode or self.state not in ("READY", "FINISHED"):
                    raise Conflict("Cannot reset this episode")
                if type(args.get("seed")) is not int or not 0 <= args["seed"] < 2**32:
                    raise ValueError("Seed out of range")
                if self.cfg["task"] not in CLASSIFIERS and args["seed"] != self.seed:
                    raise Conflict("Use Load to change this task's seed")
            elif special == "reconcile":
                if args.get("episode_id") != self.episode or self.state != "UNKNOWN":
                    raise Conflict("No interrupted command")
            else:
                self.check_frame(args)
            name = special or args.get("action")
            params = args.get("params", {})
            if not isinstance(params, dict):
                raise ValueError("Invalid params")
            plan = [] if special else motion_plan(name, params, self.frame, self.cfg, self.pick)
            if name == "close_gripper":
                depth = plan[0][1].get("force_threshold")
                if depth in self.cfg["close_depths_mm"]:
                    self.view["depth"] = depth
            origin = self.frame
            receipt = {"command_id": cmd, "episode_id": self.episode, "action": name,
                       "params": params, "status": "EXECUTING", "started_at": time.time(),
                       "start_step": origin["step"]}
            self.receipts[cmd] = key, receipt
            self.state = "RESETTING" if special == "reset" else "EXECUTING"
            self.pending = {"command_id": cmd, "action": name, "params": params}
            self.pick, self.geometry, self.note = None, None, ""
            if not special:
                self.commands += 1
            if not self.record.closed:
                self.record.action(receipt)
            self.changed()
            threading.Thread(target=self.run, args=(receipt, origin, plan, args),
                             name="motion", daemon=True).start()
            return receipt.copy()

    def run(self, rc, origin, plan, args):
        name = rc["action"]
        t0 = time.monotonic()
        try:
            if name == "reset":
                frame = self.sim.reset(args["seed"])
                with self.lock:
                    self.finalize("reset")
                    self.begin(args["seed"], frame)
                    rc.update(status="COMPLETED", new_episode_id=self.episode)
                return
            if name == "finish":
                self.finish(rc)
                return
            ok, frame, error, count = True, origin, "", 0
            if name == "reconcile":
                # This barrier runs *after* a possibly timed-out action on Kit's queue.
                self.sim.check()
                frame = self.sim.sync()
            for route, body in plan:
                with self.lock:
                    self.action_requests += 1
                ok, frame = self.sim.execute(route, body)
                count += 1
                if not ok:
                    error = "Motion incomplete. Check actual pose"
                    break
                if route == "/move":
                    distance = np.linalg.norm(np.subtract(frame["position"], body["position"]))
                    angle = (quat(frame["quaternion_wxyz"]).inv() * quat(body["quaternion_wxyz"])).magnitude()
                    if distance > .006 or angle > .06:
                        ok, error = False, "Target missed. Check actual pose"
                        break
                if route == "/move_delta":
                    target, orientation = delta_target(origin, body)
                    request = target - origin["position"]
                    actual = np.subtract(frame["position"], origin["position"])
                    angle_error = (orientation.inv() * quat(frame["quaternion_wxyz"])).magnitude()
                    rotation = max(abs(body.get(k, 0)) for k in ("drx", "dry", "drz"))
                    if ((np.linalg.norm(request) >= .001 and np.dot(request, actual) <= 0) or
                            angle_error > (max(.012, rotation*.18) if rotation else .06) or
                            np.linalg.norm(request-actual) > max(.003, .12*np.linalg.norm(request))):
                        ok, error = False, "Partial motion. Check actual pose"
                        break
                if route == "/gripper" and "position" in body and not body.get("use_adaptive_grasp"):
                    if abs(frame["grip"] - body["position"]) > .0025:
                        ok, error = False, "Opening differs from target. Check measured grip"
                        break
            delta = np.subtract(frame["position"], origin["position"])
            centre_delta = np.subtract(frame["centre"], origin["centre"])
            with self.lock:
                self.frame = frame
                self.state = "VERIFYING"
                self.changed()
                rc.update(status="COMPLETED" if ok else "FAILED", duration_s=round(time.monotonic()-t0,3),
                          step=frame["step"], actual_delta_m=delta.tolist(),
                          centre_delta_m=centre_delta.tolist(), centre=frame["centre"], grip=frame["grip"],
                          position=frame["position"], quaternion_wxyz=frame["quaternion_wxyz"],
                          executed_segments=count, note=error)
                self.state, self.pending, self.note = "READY", None, error
                self.history.append(rc.copy())
                self.record.action(rc)
                self.changed()
        except Exception:
            log.exception("Command interrupted: %s", name)
            with self.lock:
                rc.update(status="UNKNOWN", duration_s=round(time.monotonic()-t0, 3))
                self.state, self.pending, self.pick = "UNKNOWN", None, None
                self.note = "Outcome unknown. Verify before moving"
                if name == "reset":
                    # A fresh pose cannot tell us whether the seed and scene
                    # changed. Avoid recording a new scene under the old ID.
                    self.state = "ERROR"
                    self.note = "Reset interrupted. Restart the session on the server"
                if not self.record.closed:
                    self.record.action(rc)
                self.changed()

    def finish(self, rc):
        verdict = None
        try:
            verdict = self.sim.score()
            frame = self.sim.sync()
            with self.lock:
                self.frame = frame
        except Exception:
            log.exception("No verified verdict")
        with self.lock:
            rc.update(status="COMPLETED", step=self.frame["step"])
            self.state, self.pending = "FINISHED", None
            self.record.action(rc)
            self.changed()
            self.finalize("finished", verdict)

    def finalize(self, reason, verdict=None):
        if self.record and not self.record.closed:
            state = self.status()
            self.record.close({"episode_id": self.episode, "task": self.cfg["task"],
                               "gpu": self.gpu, "physics_steps": state["physics_steps"],
                               "action_requests": self.action_requests, "ui_interactions": self.ui_interactions,
                               "geometry_used": self.geometry_used, "tactile_mode": self.tactile_mode,
                               "seed": self.seed, "reason": reason, "verified": verdict is not None,
                               "completed": verdict, "command_count": self.commands,
                               "wall_time_s": round(time.monotonic()-self.start_time, 4),
                               "sim_time_s": state["sim_time_s"]})

    def close(self):
        with self.lock:
            self.sim.stream.done.set()
            self.finalize("shutdown")
