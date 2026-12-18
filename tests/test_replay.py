import json

import pytest

from scripts import replay


def action(name, **kwargs):
    return {"kind":"action", "a":name, "args":kwargs, "tactile":"private",
            "label":"private", "success":True, "notes":"private"}


def log(tmp_path, rows):
    path = tmp_path / "private_actions.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    return path


def test_replay_only_imports_commands(tmp_path):
    source = log(tmp_path, [
        {"evt":"reset", "task":"private"}, action("reset", seed=44014),
        action("gripper", action="open", position=None, use_adaptive_grasp=None),
        action("move", position=[.4, 0, .2], quaternion_wxyz=[0,1,0,0],
               tag="goto_pose", z_approach=0, gripper_pos=None),
        action("gripper", action="close", force_threshold=28.5, use_adaptive_grasp=True),
        action("move_delta", dz=.01, drx=0, dry=0, drz=0, coord="world", tag="move_delta"),
        action("gripper", action="close", force_threshold=27.0, use_adaptive_grasp=True)
    ])
    seed, actions, records = replay.load(source)
    assert seed == 44014
    assert [a for a, _ in actions] == ["open_gripper", "goto_pose", "close_gripper",
                                        "move_delta", "close_gripper"]
    assert [p["force_threshold"] for a,p in actions if a=="close_gripper"] == [28.5, 27]
    assert "private" not in json.dumps([actions, records])
    assert replay.write_audit(tmp_path, records, records, []) == 5
    assert "private" not in (tmp_path/"comparison.jsonl").read_text()


@pytest.mark.parametrize("row", [
    action("move_delta", drx=.02), action("move", z_approach=.1),
    action("gripper", action="close", press_force_N=7),
    action("gripper", action="close", tactile="private"),
    action("reset", seed=42), action("get_object_pose", name_="block")
])
def test_unmapped_parameters_abort_before_reset(tmp_path, row):
    with pytest.raises(ValueError):
        replay.load(log(tmp_path, [action("reset", seed=44014), row]))


def test_replay_stops_at_first_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    folder = tmp_path / "runs" / "e"
    folder.mkdir(parents=True)
    rows = [action("reset", seed=44014), action("gripper", action="close",
            force_threshold=28.5, use_adaptive_grasp=True), action("move_delta", dz=.01)]
    seed, actions, records = replay.load(log(tmp_path, rows))
    log(tmp_path, rows[:2]).rename(tmp_path / "actions.private")
    calls = []

    class Fake:
        runtime = tmp_path
        def request(self, path):
            assert path == "state"
            return dict(seed=44014, task="weight_classify", preview=None, episode_id="e",
                        status="READY", connected=True, command_count=calls.count("actions"))
        def run(self, state, path, **kw):
            calls.append(path)
            if path == "reset":
                return {"status":"COMPLETED", "new_episode_id":"e"}
            return {"status":"FAILED"}

    monkeypatch.setattr(replay, "Client", Fake)
    assert not replay.replay(seed, actions, records)
    assert calls == ["reset", "actions"]
    r = json.loads((folder/"replay.json").read_text())
    assert r["first_failed_action"] == 1 and r["unexecuted"] == 1
    assert not r["exact_match"] and "task_completed" not in r
