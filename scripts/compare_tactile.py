"""Offline paired comparison of completed weight_classify episodes."""
import argparse
import json
from pathlib import Path
from statistics import median


MODES = ("raw", "features")
MATCH = ("task", "gpu", "geometry_available", "settings", "dt", "render_stride")


def compare(folders, reviews, *, allow_cross_gpu=False):
    by_seed, excluded = {}, {}
    for folder in sorted(folders):
        if not (folder / "config.json").is_file():
            continue
        cfg = json.loads((folder / "config.json").read_text())
        mode, episode = cfg.get("tactile_mode"), cfg["episode_id"]
        if mode not in MODES or cfg["task"] != "weight_classify":
            continue
        path = folder / "result.json"
        result = json.loads(path.read_text()) if path.exists() else {}
        if (result.get("reason") != "finished" or result.get("verified") is not True
                or type(result.get("completed")) is not bool):
            excluded[episode] = result.get("reason", "no result") + " / no verified finish"
            continue
        if any(result[k] != cfg[k] for k in ("episode_id", "seed", "tactile_mode")):
            raise ValueError(f"Inconsistent configuration and result in {folder}")
        pair = by_seed.setdefault(cfg["seed"], {})
        if mode in pair:
            raise ValueError(f"Multiple {mode} runs for seed {cfg['seed']}. Specify one pair per seed.")
        row = {k: result[k] for k in ("episode_id", "completed", "wall_time_s", "sim_time_s")}
        row["gpu"] = cfg["gpu"]
        # Exclude time spent waiting for SSH, the browser and the operator.
        with (folder / "actions.jsonl").open() as log:
            actions = [r for r in map(json.loads, log) if r["status"] == "EXECUTING"]
        row["first_action_to_finish_s"] = (
            round(actions[-1]["started_at"] - actions[0]["started_at"], 4)
            if len(actions) > 1 and actions[-1]["action"] == "finish" else None)
        for field in ("grasped", "classification_correct"):
            value = reviews.get(episode, {}).get(field)
            if value is not None and type(value) is not bool:
                raise ValueError(f"Expected true, false or null for {episode} / {field}")
            row[field] = value
        pair[mode] = cfg, row

    pairs = []
    for seed, pair in sorted(by_seed.items()):
        if len(pair) != 2:
            (_, row), = pair.values()
            excluded[row["episode_id"]] = "no counterpart"
            continue
        mismatch = [k for k in MATCH if pair["raw"][0][k] != pair["features"][0][k]]
        if mismatch and not (allow_cross_gpu and mismatch == ["gpu"]):
            raise ValueError(f"Different settings for seed {seed}: {mismatch}")
        pairs.append({"seed": seed, "same_gpu": "gpu" not in mismatch, **{m: pair[m][1] for m in MODES}})

    summary = {}
    for mode in MODES:
        stats = summary[mode] = {}
        for field in ("grasped", "classification_correct", "completed"):
            values = [p[mode][field] for p in pairs if all(p[m][field] is not None for m in MODES)]
            stats[field] = {"correct": sum(values), "n": len(values),
                            "rate": round(sum(values) / len(values), 4) if values else None}
        for field in ("first_action_to_finish_s", "wall_time_s", "sim_time_s"):
            values = [p[mode][field] for p in pairs if all(p[m][field] is not None for m in MODES)]
            stats["median_" + field] = median(values) if values else None
    return {"paired_seeds": len(pairs), "summary": summary, "pairs": pairs, "excluded": excluded}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("episodes", nargs="*", type=Path, help="Episode directories (default: runs/*)")
    parser.add_argument("--reviews", type=Path, help="Optional post-run review JSON keyed by episode ID")
    parser.add_argument("--allow-cross-gpu", action="store_true",
                        help="Permit different physical GPU indices, keeping both in each pair")
    args = parser.parse_args()
    folders = args.episodes or (Path(__file__).resolve().parents[1] / "runs").glob("*")
    try:
        report = compare(folders, json.loads(args.reviews.read_text()) if args.reviews else {},
                         allow_cross_gpu=args.allow_cross_gpu)
    except (ValueError, KeyError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, allow_nan=False))
