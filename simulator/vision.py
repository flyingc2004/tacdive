"""Read camera and optional fingertip buffers after the same Isaac render."""
import logging
import os
import socket
import struct
import threading
import time

import msgpack
import numpy as np

log = logging.getLogger("vision")


def capture_pads(server):
    """Snapshot only already-rendered GelSight channels on the Kit thread.

    Both experiments take this path. In particular, do not call get_min_depth()
    (which may render), the full observation, or the calibration logger.
    """
    task = server._TASK
    if getattr(server, "_TASK_NAME", None) == "blind_pick_balls":
        fields = task._get_observations()["tactile"]
    else:
        fields = task._tactile_manager.get_observations(["rgb_marker", "depth", "marker"])
    # _sim_reset replaces these references after every reset.
    refs = server._MARKER_REFERENCE or {}
    pads = {}
    for side in ("left", "right"):
        source = fields.get(side + "_tactile", {})
        pad = pads[side] = {}
        image = source.get("rgb_marker")
        if image is not None:
            rgb = server._rgb_to_uint8(image)
            pad.update(rgb=rgb.tobytes(), height=rgb.shape[0], width=rgb.shape[1])
        depth = source.get("depth")
        if depth is not None and depth.numel():
            pad["depth_mm"] = float(depth.min())
        marker = source.get("marker")
        if marker is not None:
            ref = refs.get(side)
            delta = marker[1] - (ref if ref is not None else marker[0])
            pad["delta"] = delta.detach().float().cpu().numpy().astype("<f4", copy=False).tobytes()
    return {"pads": pads, "far_mm": float(task.cfg.robot.tactile_far_plane)}


class VisionTap:
    def __init__(self, server, path):
        self.server = server
        self.path = path
        self.cv = threading.Condition()
        self.pending = self.packet = None
        self.seq = 0
        self.sent = 0
        self.task = None
        self.tactile = os.environ.get("VISION_TACTILE") == "1"
        self.pad_error = False

    def attach(self):
        task = self.task = self.server._TASK
        self.native_render = task._update_render
        self.blind = self.server._TASK_NAME == "blind_pick_balls"
        self.last_step = -1
        if self.blind:
            self.tick = float(task.cfg.physics_dt)
            self.stride = max(1, round(0.05 / self.tick))
            # Gym publishes this callback after stepping. The observer is never
            # a public camera, even if it was enabled in the serving profile.
            previous = getattr(task.task, "on_frame", None)
            def on_frame(obs):
                if previous:
                    previous(obs)
                if task.step_count - self.last_step >= self.stride:
                    self.render()
            task.task.on_frame = on_frame
        else:
            self.tick = float(task.physics_dt) * int(task.cfg.decimation)
            if os.environ.get("VISION_NATIVE_RENDER") == "1":
                self.stride = int(task.cfg.render_frequency)
            else:
                self.stride = max(1, round(0.05 / self.tick))
                task.cfg.render_frequency = self.stride
            task._update_render = self.render
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        os.chmod(self.path, 0o600)
        self.sock.listen(2)
        for fn in (self.encode, self.serve):
            threading.Thread(target=fn, daemon=True, name=fn.__name__).start()
        self.sync()

    def render(self, *args, **kwargs):
        result = self.native_render(*args, **kwargs)
        # Several CaP-X paths explicitly refresh more than once at a step.
        step = int(self.task.step_count)
        if step != self.last_step:
            try:
                self.capture(False)
            except Exception:
                log.exception("Skipping invalid camera sample")
        return result

    def sync(self):
        # Only called via _run_on_main or by init_task. Do not step physics.
        if self.blind or int(self.task.last_render) != int(self.task.step_count):
            self.native_render()
        return self.capture(True)

    def capture(self, boundary):
        task, arm = self.task, self.task._robot_manager
        pose = arm.get_ee_pose()
        centre = arm.get_gripper_center_pose()
        robot = arm.robot.data
        step = int(task.step_count)
        data = {
            "seq": self.seq + 1, "step": step, "dt": self.tick, "stride": self.stride,
            "wall": time.time(), "boundary": boundary,
            "position": np.asarray(pose.p).tolist(), "quaternion_wxyz": np.asarray(pose.q).tolist(),
            "centre": np.asarray(centre.p).tolist(),
            "grip": (float(arm.get_gripper_qpos()/arm.gripper_percent2qpos(1.))
                     if self.blind else float(arm.get_gripper_percentage())),
            **self.server._physics_sample(),
            "base": robot.root_link_pos_w[0].detach().cpu().tolist(),
            "base_q": robot.root_link_quat_w[0].detach().cpu().tolist(), "cameras": {},
        }
        if self.blind and task._last_frame is not None:
            rgb = self.server._rgb_to_uint8(task._last_frame).copy()
            data["cameras"]["observer"] = {"rgb": rgb, "width": rgb.shape[1], "height": rgb.shape[0]}
        for name in (() if self.blind else ("head", "wrist")):
            camera = task._camera_manager.cameras.get(name)
            if camera is None:
                continue
            rgb = self.server._rgb_to_uint8(camera.data.output["rgb"][0, :, :, :3]).copy()
            view = {"rgb": rgb, "width": rgb.shape[1], "height": rgb.shape[0]}
            if boundary:
                # TiledCamera defaults to keeping its startup pose. The wrist
                # moves during pre_move as well as during each arm action.
                camera._update_poses(camera._ALL_INDICES)
                meta = self.server._camera_metric_data(name)
                depth = meta.pop("depth")
                if depth is not None and tuple(depth.shape) == rgb.shape[:2]:
                    view.update(meta, depth=depth.float().cpu().numpy().astype("<f4", copy=False).tobytes())
            data["cameras"][name] = view
        if not self.blind and "head" not in data["cameras"]:
            raise ValueError("Main camera missing")
        if self.tactile:
            try:
                data["tactile"] = capture_pads(self.server)
                self.pad_error = False
            except Exception:
                # A failed sensor read must not drop an action's boundary frame.
                if not self.pad_error:
                    log.exception("Fingertip sample unavailable at step %s", step)
                self.pad_error = True
        self.seq = data["seq"]
        self.last_step = step
        with self.cv:
            self.pending = data
            self.cv.notify_all()
        return self.seq

    def encode(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.pending is not None)
                item, self.pending = self.pending, None
            try:
                for camera in item["cameras"].values():
                    # Keep the local transport lossless. Kit bundles its own
                    # Pillow plugins; JPEG encoding belongs in the web process.
                    camera["rgb"] = camera["rgb"].tobytes()
                blob = msgpack.packb(item, use_bin_type=True)
                with self.cv:
                    self.packet = struct.pack("!I", len(blob)) + blob
                    self.sent = item["seq"]
                    self.cv.notify_all()
            except Exception:
                log.exception("Camera encoding failed")

    def serve(self):
        while True:
            conn, _ = self.sock.accept()
            with conn:
                conn.settimeout(4)
                prev = 0
                try:
                    while True:
                        with self.cv:
                            fresh = self.cv.wait_for(lambda: self.sent != prev, timeout=2)
                            prev = self.sent
                            packet = self.packet if fresh else bytes(4)
                        conn.sendall(packet)
                except OSError:
                    pass
