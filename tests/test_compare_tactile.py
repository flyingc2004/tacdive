import json

import pytest

from scripts.compare_tactile import compare


def episode(root, name, mode, seed, *, completed=True, reason="finished", geometry=True, gpu=7):
    path = root / name
    path.mkdir()
    common = dict(episode_id=name, seed=seed, tactile_mode=mode)
    cfg = dict(common, task="weight_classify", gpu=gpu, geometry_available=geometry,
               settings={}, dt=1/120, render_stride=6)
    result = dict(common, reason=reason, wall_time_s=101, sim_time_s=6,
                  verified=reason == "finished", completed=completed)
    (path / "config.json").write_text(json.dumps(cfg))
    (path / "result.json").write_text(json.dumps(result))
    rows = [dict(status="EXECUTING", action=action, started_at=started)
            for action, started in (("open_gripper", 50), ("finish", 89))]
    (path / "actions.jsonl").write_text("\n".join(map(json.dumps, rows)))
    return path


def test_pairing_uses_verified_finishes_and_matched_reviews(tmp_path):
    episode(tmp_path, "a1", "raw", 1, completed=False)
    episode(tmp_path, "b1", "features", 1)
    episode(tmp_path, "a2", "raw", 2)
    episode(tmp_path, "b2", "features", 2, reason="reset")
    episode(tmp_path, "off", "off", 3)
    report = compare(tmp_path.iterdir(), {"a1": {"grasped": True},
                                         "b1": {"grasped": True, "classification_correct": True}})
    assert report["paired_seeds"] == 1
    assert set(report["excluded"]) == {"a2", "b2"}
    raw, features = report["summary"]["raw"], report["summary"]["features"]
    assert raw["completed"]["rate"] == 0 and features["completed"]["rate"] == 1
    assert raw["grasped"]["rate"] == features["grasped"]["rate"] == 1
    assert features["classification_correct"]["rate"] is None
    assert raw["median_first_action_to_finish_s"] == 39


def test_duplicate_or_mismatched_pair_is_not_cherry_picked(tmp_path):
    a = episode(tmp_path, "a", "raw", 1)
    b = episode(tmp_path, "b", "features", 1, geometry=False)
    with pytest.raises(ValueError, match="geometry_available"):
        compare([a, b], {})
    with pytest.raises(ValueError, match="Multiple raw"):
        compare([a, a], {})


def test_cross_gpu_is_explicit_and_keeps_other_checks(tmp_path):
    a = episode(tmp_path, "a", "raw", 1)
    b = episode(tmp_path, "b", "features", 1, gpu=0)
    with pytest.raises(ValueError, match="gpu"):
        compare([a, b], {})
    pair, = compare([a, b], {}, allow_cross_gpu=True)["pairs"]
    assert not pair["same_gpu"]
    assert (pair["raw"]["gpu"], pair["features"]["gpu"]) == (7, 0)
    c = episode(tmp_path, "c", "features", 1, gpu=0, geometry=False)
    with pytest.raises(ValueError, match="geometry_available"):
        compare([a, c], {}, allow_cross_gpu=True)
