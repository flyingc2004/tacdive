"""One local producer, independent consumers. No physics from the network thread."""
import logging
import socket
import struct
import threading
import time

import cv2
import msgpack
import numpy as np

from backend.cameras.tactile import decode_pads, public_pads

log = logging.getLogger(__name__)


def read_exact(conn, size):
    buf = bytearray(size)
    todo = memoryview(buf)
    while todo:
        n = conn.recv_into(todo)
        if n == 0:
            raise EOFError
        todo = todo[n:]
    return buf


def decode(raw):
    data = msgpack.unpackb(raw, raw=False)
    if "tactile" in data:
        data["tactile"] = decode_pads(data["tactile"])
    for cam in data["cameras"].values():
        shape = (cam["height"], cam["width"])
        rgb = np.frombuffer(cam.pop("rgb"), np.uint8).reshape(*shape, 3)
        ok, image = cv2.imencode(".jpg", rgb[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise ValueError("Invalid RGB frame")
        cam["jpeg"] = image.tobytes()
        if "depth" in cam:
            cam["depth"] = np.frombuffer(cam["depth"], "<f4").reshape(shape)
    return data


def public_frame(frame, tactile_mode="off"):
    if not frame:
        return None
    return {
        **{k: frame[k] for k in ("seq", "step", "wall", "position", "quaternion_wxyz", "centre", "grip")},
        **({"tactile": public_pads(frame, tactile_mode)} if tactile_mode in ("raw", "features") else {}),
        "cameras": {k: {"width": v["width"], "height": v["height"],
                        "selectable": all(v.get(field) is not None for field in
                                          ("depth", "intrinsics", "pos_w", "quat_w_ros"))}
                    for k, v in frame["cameras"].items() if k in ("head", "wrist")}
    }


class Stream:
    def __init__(self, path, on_frame):
        self.path, self.on_frame = str(path), on_frame
        self.cv = threading.Condition()
        self.done = threading.Event()
        self.last = None
        self.heartbeat = 0.

    def start(self):
        threading.Thread(target=self.loop, name="rgbd-receiver", daemon=True).start()

    @property
    def connected(self):
        return time.monotonic() - self.heartbeat < 7

    def wait_for(self, seq):
        with self.cv:
            if not self.cv.wait_for(lambda: self.last and self.last["seq"] >= seq, 15):
                raise TimeoutError("No fresh frame")
            return self.last

    def loop(self):
        while not self.done.is_set():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                    c.settimeout(8)
                    c.connect(self.path)
                    while not self.done.is_set():
                        size, = struct.unpack("!I", read_exact(c, 4))
                        self.heartbeat = time.monotonic()
                        if size == 0:
                            continue
                        if size > 32 * 1024 * 1024:
                            raise ValueError("Oversize frame")
                        frame = decode(read_exact(c, size))
                        with self.cv:
                            if self.last and self.last["seq"] >= frame["seq"]:
                                continue
                            self.last = frame
                            self.cv.notify_all()
                        self.on_frame(frame)
            except (EOFError, OSError, ValueError) as exc:
                self.heartbeat = 0
                if not self.done.is_set():
                    log.warning("Local camera connection unavailable (%s)", type(exc).__name__)
                    self.done.wait(1)
