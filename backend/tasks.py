"""Public operator capabilities, shared by the owner, web and Kit processes."""
import json
from pathlib import Path


CLASSIFIERS = ("weight_classify", "grasp_classify", "hardness_classify")
BLOCK = ("block", "blue_plate", "yellow_plate")
# Label, instruction, pose names, grasp names. No actor discovery or free-form selectors.
TASKS = {
    "weight_classify": ("Weight", "Light: blue  /  Heavy: yellow", BLOCK, ("block",)),
    "grasp_classify": ("Roughness", "Rough: orange  /  Smooth: green",
                       ("prism", "orange_pad", "green_pad"), ("prism",)),
    "hardness_classify": ("Hardness", "Soft: blue  /  Hard: yellow", BLOCK, ("block",)),
    "tactile_memory_match": ("Combination", "Place the matching candidate on the pad",
                             ("reference_object", "candidate_left", "candidate_right", "match_slot"),
                             ("reference_object", "candidate_left", "candidate_right")),
    "tension_strap": ("Strap", "Follow the tension sequence",
                      ("free_handle", "elastic_strap"), ("free_handle", "elastic_strap")),
    "bulb_tightening": ("Bulb", "Tighten the light bulb", ("light_bulb",), ("light_bulb",)),
    "blind_pick_balls": ("Blind box", "Place the textured ball in the bowl", (), ()),
}
LABELS = {name: spec[0] for name, spec in TASKS.items()}


def scene_names(task, grasp=False):
    return TASKS[task][3 if grasp else 2]


def task_config(task):
    label, goal, _, _ = TASKS[task]
    cfg = json.loads((Path(__file__).resolve().parents[1] / "configs/weight_classify.json").read_text())
    cfg.update(task=task, label=label, goal=goal)
    if task not in CLASSIFIERS:
        cfg.update(centre_min_m=[.20, -.42, .008], centre_max_m=[.76, .36, .45])
    if task == "blind_pick_balls":
        cfg["cameras"] = []
        cfg["actions"].remove("move_to_point")
    if task == "bulb_tightening":
        cfg["actions"].append("rotate_gripper")
    return cfg
