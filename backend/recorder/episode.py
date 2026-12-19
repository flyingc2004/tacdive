"""Record public states and local camera files. Video export runs outside the control path."""
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time

from backend.cameras.tactile import pad_images

BASE = Path(__file__).resolve().parents[2]


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temp.replace(path)


class Episode:
    def __init__(self, path, config):
        self.path = Path(path)
        self.stage = self.path / ".frames"
        self.stage.mkdir(parents=True, mode=0o700)
        write_json(self.path / "config.json", config)
        self.items = queue.Queue(64)
        self.error = None
        self.dropped = 0
        self.closed = False
        self.start = time.monotonic()
        self.last = -1
        self.thread = threading.Thread(target=self.save, name="record-frames", daemon=True)
        self.thread.start()

    def action(self, event):
        with (self.path / "actions.jsonl").open("a") as log:
            log.write(json.dumps(event, allow_nan=False) + "\n")

    def frame(self, state, rgb, force=False):
        if self.closed or self.error:
            return
        now = time.monotonic() - self.start
        if not force and now - self.last < .095:
            return
        # UI events and the final pose are always kept; intermediate RGB may be dropped.
        try:
            self.items.put((now, state, rgb), block=force, timeout=1 if force else None)
            self.last = now
        except queue.Full:
            self.dropped += 1

    def save(self):
        try:
            with (self.path / "states.jsonl").open("w", buffering=1) as log:
                saved = None
                while (item := self.items.get()) is not None:
                    now, state, rgb = item
                    seq = rgb["seq"]
                    if saved != seq:
                        for name, camera in rgb["cameras"].items():
                            (self.stage / f"{seq}-{name}.jpg").write_bytes(camera["jpeg"])
                        for side, image in pad_images(state, rgb):
                            (self.stage / f"{seq}-{side}.png").write_bytes(image)
                        saved = seq
                    log.write(json.dumps(dict(state, elapsed_s=round(now, 4)), allow_nan=False) + "\n")
        except Exception as exc:
            self.error = type(exc).__name__

    def close(self, result):
        if self.closed:
            return
        self.closed = True
        self.items.put(None, timeout=3)
        self.thread.join(8)
        write_json(self.path / "result.json", {**result, "recording_error": self.error,
                                              "dropped_frames": self.dropped})
        if not self.error:
            with (self.path / "export.log").open("wb") as log:
                subprocess.Popen([str(BASE / "scripts/export.sh"), str(self.path)],
                                 cwd=BASE, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True)
