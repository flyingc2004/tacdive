"""Exclusive HTTP client to a supervisor-owned instance. Never forward arbitrary payloads."""
import requests
from backend.cameras.stream import Stream


class CapX:
    def __init__(self, runtime, port, task, on_frame):
        self.host = f"http://127.0.0.1:{port}"
        self.task = task
        self.pid = int((runtime / "sim.pid").read_text())
        self.client = requests.Session()
        self.client.trust_env = False
        self.client.headers["X-Sim-Key"] = (runtime / "internal.key").read_text().strip()
        self.stream = Stream(runtime / "rgb.sock", on_frame)

    def rpc(self, path, data=None, timeout=40, *, query=None):
        res = self.client.request("GET" if data is None else "POST", self.host + path,
                                  json=data, params=query, timeout=(4, timeout), allow_redirects=False)
        if res.status_code != 200:
            raise RuntimeError(f"Simulation HTTP {res.status_code}")
        return res.json()

    def check(self):
        health = self.rpc("/health")
        if health.get("task") != self.task or health.get("status") != "ok":
            raise RuntimeError("Simulation identity mismatch")

    def sync(self):
        report = self.rpc("/vision/sync", {})
        if report["pid"] != self.pid or report["task"] != self.task:
            raise RuntimeError("Simulation instance changed")
        self.limit = report["limit"]
        return self.stream.wait_for(report["seq"])

    def reset(self, seed):
        self.check()
        reply = self.rpc("/reset", {"seed": seed}, 660)
        if reply.get("success") is not True or reply.get("seed") != seed:
            raise RuntimeError("Reset incomplete")
        return self.sync()

    def execute(self, route, params):
        if route not in ("/move_delta", "/move", "/gripper"):
            raise ValueError("Forbidden motion")
        reply = self.rpc(route, params, 1800)
        ok = reply.get("success") is True and reply.get("plan_success") is True
        # Discard raw message, tactile payload and all task-specific diagnostics.
        return ok, self.sync()

    def lookup(self, name, grasp):
        # Never forward free-form selectors to the simulator's substring search.
        if grasp and name == "block":
            return self.rpc("/grasp_pose", query={"object_name": name, "allow_ground_truth": True})
        if not grasp and name in ("block", "blue_plate", "yellow_plate"):
            return self.rpc("/object_pose", query={"object_name": name, "return_bbox_extent": True})
        raise ValueError("Unsupported object")

    def score(self):
        result = self.rpc("/check_success")
        flag = result.get("completed")
        return flag if type(flag) is bool and result.get("verified") is True else None
