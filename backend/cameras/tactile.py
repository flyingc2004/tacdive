"""GelSight processing on the camera receiver, outside Isaac's render loop."""
import logging
import math

import cv2
import numpy as np

log = logging.getLogger(__name__)
SIDES = ("left", "right")
MODES = ("off", "raw", "features")
FEATURES = ("contact", "marker_displacement_px", "marker_coherence",
            "marker_shear_dx", "marker_shear_dy", "marker_anisotropy")


def marker_values(delta):
    """Match CaP-X _sim_get_tactile_data, including its two different means."""
    if not delta.size or not np.isfinite(delta).all():
        return {}
    vector = delta.mean(axis=0)
    mean_norm = float(np.linalg.norm(delta, axis=1).mean())
    coherence = float(np.linalg.norm(vector) / mean_norm) if mean_norm > 1e-6 else 0.
    return {
        "marker_displacement_px": round(float(np.abs(delta).mean()), 4),
        "marker_coherence": round(coherence, 4),
        "marker_shear_dx": round(float(vector[0]), 4),
        "marker_shear_dy": round(float(vector[1]), 4),
    }


def decode_pad(pad, far_mm):
    result = {}
    depth = pad.get("depth_mm")
    if depth is not None and math.isfinite(depth) and depth > 0:
        result["depth_mm"] = round(depth, 3)
        result["contact"] = depth < far_mm - 0.1
    if pad.get("rgb"):
        rgb = np.frombuffer(pad["rgb"], np.uint8).reshape(pad["height"], pad["width"], 3)
        ok, image = cv2.imencode(".png", rgb[:, :, ::-1], [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if ok:
            result["png"] = image.tobytes()
        # Same uncompressed marker pixels and axis order as _rgb_tensor_anisotropy.
        if min(rgb.shape[:2]) > 1:
            gray = rgb.mean(axis=2)
            row = float(np.abs(np.diff(gray, axis=0)).mean())
            col = float(np.abs(np.diff(gray, axis=1)).mean())
            result["marker_anisotropy"] = row / col if col > 1e-9 else None
    if pad.get("delta"):
        result.update(marker_values(np.frombuffer(pad["delta"], "<f4").reshape(-1, 2)))
    return result


def decode_pads(sample):
    pads = {}
    for side in SIDES:
        try:
            pads[side] = decode_pad(sample["pads"][side], sample["far_mm"])
        except (KeyError, TypeError, ValueError, cv2.error):
            log.warning("Invalid %s fingertip sample", side)
            pads[side] = {}
    return pads


def public_pads(frame, mode):
    """Only these fields can enter HTTP, WebSocket metadata or the recording."""
    result = {}
    for side in SIDES:
        pad = frame.get("tactile", {}).get(side, {})
        values = result[side] = {"png_bytes": len(pad.get("png", b"")),
                                 "depth_mm": pad.get("depth_mm")}
        if mode == "features":
            values.update({k: pad.get(k) for k in FEATURES})
    return result


def pad_images(state, frame):
    """Ordered PNG suffixes. Legacy and vision-only frames have no suffix."""
    pads = state["frame"].get("tactile", {})
    for side in SIDES:
        if pads.get(side, {}).get("png_bytes"):
            yield side, frame["tactile"][side]["png"]
