"""Replay recorded SkillOpt commands through the same API as the visual console."""
import argparse
import json
from pathlib import Path
import time
import uuid

import requests

ROOT = Path(__file__).resolve().parents[1]


def read_actions(path):
    """Discard events, observations, completion fields and all other metadata."""
    with Path(path).open() as reader:
        for line in reader:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("kind") == "action":
                yield row["a"], row["args"]


def convert(name, raw):
    """Only translate operations that the console can reproduce without changes."""
    p = dict(raw)
    if name == "move":
        if (p.pop("z_approach", 0) != 0 or p.pop("gripper_action", None) is not None
                or p.pop("gripper_pos", None) is not None or p.pop("tag", "goto_pose") != "goto_pose"
                or set(p) != {"position", "quaternion_wxyz"}):
            raise ValueError("Unsupported absolute pose parameters")
        return "goto_pose", p
    if name == "move_delta":
        if (any(p.pop(k, 0) != 0 for k in ("drx", "dry", "drz"))
                or p.pop("tag", "move_delta") != "move_delta"
                or p.keys() - {"dx", "dy", "dz", "coord"}):
            raise ValueError("Unsupported delta parameters")
        return name, p
    if name == "gripper":
        op = p.pop("action")
        if (op not in ("open", "close") or p.pop("press_force_N", None) is not None
                or p.keys() - {"force_threshold", "use_adaptive_grasp", "position"}):
            raise ValueError("Unsupported gripper parameters")
        p = {k: v for k, v in p.items() if v is not None}
        if op == "open" and p.keys() - {"position"}:
            raise ValueError("Adaptive open unsupported")
        if op == "close" and "use_adaptive_grasp" not in p:
            # Native weight_classify defaults to non-adaptive close, unlike this GUI.
            p["use_adaptive_grasp"] = False
        return op + "_gripper", p
    raise ValueError(f"Unsupported operation {name!r}")


def load(path):
    records = list(read_actions(path))
    if len(records) < 2 or records[0][0] != "reset" or set(records[0][1]) != {"seed"}:
        raise ValueError("Expected one initial reset with a seed, followed by actions")
    seed = records[0][1]["seed"]
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Invalid seed")
    actions = [convert(name, params) for name, params in records[1:]]
    json.dumps(actions, allow_nan=False)
    return seed, actions, records


class Client:
    def __init__(self):
        opts = json.loads((ROOT / ".runtime/owner.json").read_text())
        self.runtime = Path(opts["dir"])
        if not (self.runtime / "ready").exists():
            raise RuntimeError("Wait for the local console to become ready")
        self.url = f"http://127.0.0.1:{opts['web']}/api/v1/"
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.headers["Authorization"] = "Bearer " + (self.runtime / "web.key").read_text().strip()

    def request(self, path, data=None):
        response = self.http.request("GET" if data is None else "POST", self.url + path,
                                     json=data, timeout=(3, 15), allow_redirects=False)
        response.raise_for_status()
        return response.json()

    def run(self, state, path, **payload):
        cmd = uuid.uuid4().hex
        result = self.request(path, dict(episode_id=state["episode_id"], command_id=cmd,
                                         frame_seq=state["frame"]["seq"], **payload))
        deadline = time.monotonic() + 1900
        while result["status"] == "EXECUTING":
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Unconfirmed command {cmd}. Do not resubmit.")
            time.sleep(.25)
            result = self.request("actions/" + cmd)
        return result


def write_audit(folder, records, actual, results):
    """Keep a portable per-command comparison without copying the private logs."""
    matched = 0
    with (folder / "comparison.jsonl").open("w") as fp:
        for i, (name, params) in enumerate(records):
            current = actual[i] if i < len(actual) else None
            row = {"step": i, "source_action": name, "source_args": params,
                   "native_action": current[0] if current else None,
                   "native_args": current[1] if current else None,
                   "matched": current == (name, params)}
            if 0 < i <= len(results):
                rc = results[i-1]
                row.update({k: rc.get(k) for k in ("command_id", "status", "duration_s",
                                                    "position", "centre_delta_m", "grip")})
            if i and row["matched"]:
                matched += 1
            fp.write(json.dumps(row, allow_nan=False) + "\n")
    return matched


def replay(seed, actions, records):
    api = Client()
    state = api.request("state")
    if (state["task"] != "weight_classify" or state["seed"] != seed or not state["connected"]
            or state["status"] != "READY" or state["command_count"] or state["preview"]):
        raise RuntimeError("Start an unused weight_classify session with the recorded seed")
    reset = api.run(state, "reset", seed=seed)
    if reset["status"] != "COMPLETED":
        raise RuntimeError("Reset not confirmed")
    episode = reset["new_episode_id"]
    folder = ROOT / "runs" / episode
    print("Replay episode", episode, flush=True)
    results = []
    for i, (name, params) in enumerate(actions, start=1):
        state = api.request("state")
        if (state["episode_id"] != episode or state["command_count"] != i-1
                or state["status"] != "READY" or state["seed"] != seed):
            raise RuntimeError("Unexpected change in session. Replay stopped.")
        rc = api.run(state, "actions", action=name, params=params)
        results.append(rc)
        print(f"{i:02d}/{len(actions)} {name} {params.get('force_threshold','')} "
              f"{rc['status']} {rc.get('duration_s')}s {rc.get('note','')}", flush=True)
        if rc["status"] != "COMPLETED":
            break

    state = api.request("state")
    if state["episode_id"] != episode or state["command_count"] != len(results):
        raise RuntimeError("Another operator changed the scene")
    complete = len(results) == len(actions) and results[-1]["status"] == "COMPLETED"
    if complete:
        if api.run(state, "finish")["status"] != "COMPLETED":
            raise RuntimeError("Finish not confirmed")
    # Audit after motion. These files and verdicts never influence any command.
    actual = list(read_actions(api.runtime / "actions.private"))
    matched = write_audit(folder, records, actual, results)
    mismatches = [i for i, (r, a) in enumerate(zip(records, actual)) if r != a]
    matches = not mismatches and len(records) == len(actual)
    summary = dict(episode_id=episode, seed=seed, expected=len(actions), sent=len(results),
                   completed_actions=sum(r["status"] == "COMPLETED" for r in results),
                   native_actions=max(0, len(actual)-1), matched_actions=matched, exact_match=matches,
                   differences=mismatches, full_sequence=complete,
                   unexecuted=len(actions)-len(results),
                   first_failed_action=None if complete else len(results),
                   duration_s=round(sum(r.get("duration_s", 0) for r in results), 3))
    if complete:
        verdict = json.loads((folder / "result.json").read_text())
        summary.update(verified=verdict["verified"], task_completed=verdict["completed"])
    (folder / "replay.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary), flush=True)
    return complete and matches


if __name__ == "__main__":
    import os
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="SkillOpt private_actions.jsonl")
    parser.add_argument("--execute", action="store_true", help="reset and run on the local console")
    args = parser.parse_args()
    seed, actions, records = load(args.log)
    print("Seed", seed, "actions", len(actions), "close depths (mm)",
          [p.get("force_threshold") for a, p in actions if a == "close_gripper"], flush=True)
    if args.execute and not replay(seed, actions, records):
        raise SystemExit(1)
