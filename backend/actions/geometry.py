"""Geometry in metres, base frame, WXYZ. Only depth from the selected frame is used."""
import numpy as np
from scipy.spatial.transform import Rotation


def vec(value, length=3):
    a = np.asarray(value)
    if a.shape != (length,) or a.dtype.kind not in "iuf" or not np.isfinite(a).all():
        raise ValueError("Expected a finite vector")
    return a.astype(float)


def quat(q):
    q = vec(q, 4)
    if abs(np.linalg.norm(q) - 1) > 0.001:
        raise ValueError("Expected unit WXYZ quaternion")
    return Rotation.from_quat(q, scalar_first=True)


def check_centre(point, cfg):
    if np.any(point < cfg["centre_min_m"]) or np.any(point > cfg["centre_max_m"]):
        raise ValueError("Outside gripper workspace")


def back_project(frame, name, x, y):
    view = frame["cameras"].get(name)
    if not view or any(view.get(k) is None for k in ("intrinsics", "pos_w", "quat_w_ros", "depth")):
        raise ValueError("No calibrated depth")
    w, h = view["width"], view["height"]
    if type(x) is not int or type(y) is not int or not (1 <= x < w-1 and 1 <= y < h-1):
        raise ValueError("Select a pixel inside the image")
    depth = view["depth"]
    if depth.shape != (h, w):
        raise ValueError("Unaligned RGB and depth")
    window = depth[y-1:y+2, x-1:x+2]
    if not np.isfinite(window).all() or window.min() <= 0 or np.ptp(window) > .018:
        raise ValueError("Depth edge or gap. Select a flat area")
    z = float(np.median(window))
    K = np.asarray(view["intrinsics"], dtype=float)
    if K.shape != (3, 3) or not np.isfinite(K).all() or abs(np.linalg.det(K)) < 1e-8:
        raise ValueError("Invalid camera calibration")
    ray = np.linalg.solve(K, [x, y, 1.])
    world = vec(view["pos_w"]) + quat(view["quat_w_ros"]).apply(z * ray)
    return quat(frame["base_q"]).inv().apply(world - vec(frame["base"]))


def tool_offset(frame):
    # Calibrate the rigid transform from the robot's own two measured poses.
    current = quat(frame["quaternion_wxyz"])
    return current.inv().apply(vec(frame["centre"]) - vec(frame["position"]))


def centre_at(frame, position, rotation):
    return vec(position) + rotation.apply(tool_offset(frame))


def at_centre(frame, centre, rotation, cfg):
    check_centre(centre, cfg)
    position = centre - rotation.apply(tool_offset(frame))
    if position[2] < .01:
        raise ValueError("Flange below limit")
    return {"position": position.tolist(),
            "quaternion_wxyz": rotation.as_quat(scalar_first=True).tolist()}


def scene_pose(frame, name, grasp, data):
    """Convert simulator world poses to robot base. Only return public geometry."""
    if not grasp and data.get("found") is not True:
        raise ValueError("Object unavailable")
    base_inv = quat(frame["base_q"]).inv()
    pos = base_inv.apply(vec(data.get("position")) - vec(frame["base"]))
    rot = base_inv * quat(data.get("quaternion_wxyz"))
    pose = {"kind": "grasp" if grasp else "object", "object_name": name,
            "seq": frame["seq"], "position": pos.tolist(),
            "quaternion_wxyz": rot.as_quat(scalar_first=True).tolist()}
    if grasp:
        pose["centre"] = centre_at(frame, pos, rot).tolist()
    elif data.get("bbox_extent") is not None:
        size = vec(data["bbox_extent"])
        if np.any(size <= 0):
            raise ValueError("Invalid bounding box")
        pose["bbox_extent"] = size.tolist()
    return pose


def preview_point(frame, cfg, camera, x, y):
    surface = back_project(frame, camera, x, y)
    hi = cfg["centre_max_m"]
    if not -0.005 <= surface[2] <= hi[2] - cfg["hover_m"]:
        raise ValueError("Point outside table depth range")
    centre = surface + [0, 0, cfg["hover_m"]]
    target = at_centre(frame, centre, quat(frame["quaternion_wxyz"]), cfg)
    return {"camera": camera, "x": x, "y": y, "surface": surface.tolist(),
            "centre": centre.tolist(), "pose": target, "seq": frame["seq"]}


def waypoint_plan(frame, pick, cfg):
    current, target = vec(frame["centre"]), vec(pick["centre"])
    height = max(current[2], target[2], cfg["travel_z_m"])
    waypoints = []
    for p in (np.r_[current[:2], height], np.r_[target[:2], height], target):
        if np.linalg.norm(current - p) > .001:
            waypoints.append(("/move", at_centre(frame, p, quat(frame["quaternion_wxyz"]), cfg)))
            current = p
    if not waypoints:
        raise ValueError("Already at hover point")
    return waypoints


def delta_target(frame, body):
    """Match the native Pose.add_bias then Pose.add_rotation convention."""
    rotation = quat(frame["quaternion_wxyz"])
    shift = np.array([body[k] for k in ("dx", "dy", "dz")])
    change = Rotation.from_euler("xyz", [body.get(k, 0.) for k in ("drx", "dry", "drz")])
    pos = vec(frame["position"])
    if body["coord"] == "ee":
        target = pos + rotation.apply(shift)
    else:
        target = change.apply(pos + shift)
    return target, change * rotation


def motion_plan(name, args, frame, cfg, pick):
    if name not in cfg["actions"]:
        raise ValueError("Action unavailable")
    def only(*fields):
        if args.keys() - set(fields):
            raise ValueError("Unexpected action parameter")
    def number(key, default=0.):
        val = args.get(key, default)
        if type(val) not in (int, float) or not np.isfinite(float(val)):
            raise ValueError("Expected finite number")
        return float(val)

    here, pos = vec(frame["centre"]), vec(frame["position"])
    rot = quat(frame["quaternion_wxyz"])
    if name == "move_to_point":
        only("preview_id")
        if (not pick or pick["seq"] != frame["seq"] or pick["id"] != args.get("preview_id")):
            raise ValueError("Select the target again")
        return waypoint_plan(frame, pick, cfg)
    if name == "move_delta":
        only("dx", "dy", "dz", "drx", "dry", "drz", "coord")
        shift = {k:number(k) for k in ("dx", "dy", "dz")}
        turns = {k:number(k) for k in ("drx", "dry", "drz") if k in args}
        coord = args.get("coord", "world")
        distance = max(map(abs, shift.values()))
        angle = max(map(abs, turns.values()), default=0.)
        if coord not in ("world", "ee") or distance > .1 or angle > .5:
            raise ValueError("Use world or ee axes, up to 100 mm and 0.5 rad per axis")
        if distance < .002 and angle < .02:
            raise ValueError("Enter at least 2 mm or 0.02 rad on one axis")
        body = dict(shift, **turns, coord=coord, tag="move_delta")
        p, q = delta_target(frame, body)
        check_centre(centre_at(frame, p, q), cfg)
        if p[2] < .01:
            raise ValueError("Flange below limit")
        return [("/move_delta", body)]
    if name == "rotate_gripper":
        only("angle_rad", "steps", "feed_lead_m")
        angle, steps = number("angle_rad"), args.get("steps")
        if not 0 < abs(angle) <= 2*np.pi or type(steps) is not int or not 1 <= steps <= 800:
            raise ValueError("Enter a nonzero turn up to 360 degrees and 1-800 integer steps")
        body = {"object_name": "light_bulb", "angle_rad": angle, "steps": steps}
        # An omitted lead requests a plain rotation. Zero explicitly requests servo mode.
        if "feed_lead_m" in args:
            lead = number("feed_lead_m")
            if abs(lead) > .1:
                raise ValueError("Feed limited to 100 mm per revolution")
            check_centre(here - [0, 0, abs(angle)*lead/(2*np.pi)], cfg)
            body["feed_lead_m"] = lead
        return [("/rotate_gripper", body)]
    if name == "rotate_ee":
        only("axis", "angle_rad")
        axis, angle = args.get("axis"), number("angle_rad")
        if axis not in ("x", "y", "z") or not 0 < abs(angle) <= .5:
            raise ValueError("Rotation must be 0–0.5 radians around x, y or z")
        # Rotate in place about the measured flange, in local axes.
        dest = rot * Rotation.from_euler(axis, angle)
        target = at_centre(frame, pos + dest.apply(rot.inv().apply(here-pos)), dest, cfg)
        return [("/move", target)]
    if name == "goto_pose":
        only("position", "quaternion_wxyz", "reference", "z_approach")
        p, q = vec(args.get("position")), quat(args.get("quaternion_wxyz"))
        reference = args.get("reference", "flange")
        if reference == "centre":
            centre = p
            body = at_centre(frame, centre, q, cfg)
        elif reference == "flange":
            centre = centre_at(frame, p, q)
            check_centre(centre, cfg)
            if p[2] < .01:
                raise ValueError("Flange below limit")
            # Preserve the supplied flange pose exactly for action replay.
            body = {"position": p.tolist(), "quaternion_wxyz": args["quaternion_wxyz"]}
        else:
            raise ValueError("Expected flange or centre")
        approach = number("z_approach")
        if approach < 0:
            raise ValueError("Approach must be non-negative")
        if approach:
            check_centre(centre + [0, 0, approach], cfg)
            body["z_approach"] = approach
        return [("/move", dict(body, tag="goto_pose"))]
    if name == "open_gripper":
        only("position")
        if "position" not in args:
            return [("/gripper", {"action": "open"})]
        width = number("position")
        if not 0 <= width <= 1:
            raise ValueError("Opening must be in [0,1]")
        return [("/gripper", {"action": "open", "position": width})]
    if name == "close_gripper":
        only("position", "force_threshold", "use_adaptive_grasp")
        if not args:
            return [("/gripper", {"action": "close", **cfg["gripper"]})]
        adaptive = args.get("use_adaptive_grasp", "position" not in args)
        if type(adaptive) is not bool:
            raise ValueError("use_adaptive_grasp must be a boolean")
        body = {"action": "close", "use_adaptive_grasp": adaptive}
        if "force_threshold" in args:
            depth = number("force_threshold")
            if not adaptive or not 0 < depth < cfg["gel_far_plane_mm"]:
                raise ValueError("Expected an adaptive close with a valid gel depth in mm")
            body["force_threshold"] = depth
        if "position" in args:
            width = number("position")
            if not 0 <= width <= 1:
                raise ValueError("Opening must be in [0,1]")
            body["position"] = width
        return [("/gripper", body)]
    raise ValueError("Unsupported action")
