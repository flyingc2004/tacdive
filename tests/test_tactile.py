from types import SimpleNamespace
from unittest.mock import Mock

import msgpack
import numpy as np
import pytest

from backend.cameras.stream import decode
from backend.cameras.tactile import public_pads
from simulator.vision import capture_pads


def test_snapshot_uses_rendered_gels_and_the_current_reset_reference():
    torch = pytest.importorskip("torch")
    image = torch.tensor([[0, 2], [1, 3]], dtype=torch.uint8)[..., None].repeat(1, 1, 3)
    marker = torch.tensor([[[0., 0.], [0., 1.]], [[3., 4.], [6., 7.]]])
    ref = torch.tensor([[2., 4.], [6., 8.]])
    sample = dict(rgb_marker=image, depth=torch.tensor([33.89996, 34.]), marker=marker)
    manager = Mock()
    manager.get_observations.return_value = {
        "left_tactile": sample,
        "right_tactile": dict(sample, depth=torch.tensor([34.])),
    }
    task = SimpleNamespace(_tactile_manager=manager, _update_render=Mock(), _step=Mock(),
                           cfg=SimpleNamespace(robot=SimpleNamespace(tactile_far_plane=34.)))
    server = SimpleNamespace(_TASK=task, _MARKER_REFERENCE={"left": ref, "right": ref},
                             _rgb_to_uint8=lambda t: t.numpy())
    first = capture_pads(server)
    server._MARKER_REFERENCE = {"left": marker[1], "right": marker[1]}
    second = capture_pads(server)
    manager.get_observations.assert_called_with(["rgb_marker", "depth", "marker"])
    manager.get_min_depth.assert_not_called()
    task._step.assert_not_called()
    task._update_render.assert_not_called()
    image.zero_()
    marker.zero_()
    frame = decode(msgpack.packb(dict(cameras={}, tactile=first), use_bin_type=True))
    left, right = frame["tactile"].values()
    assert left["depth_mm"] == 33.9 and left["contact"] is True
    assert right["depth_mm"] == 34. and right["contact"] is False
    assert left["marker_displacement_px"] == .5
    assert left["marker_coherence"] == .7071
    assert (left["marker_shear_dx"], left["marker_shear_dy"]) == (.5, -.5)
    assert left["marker_anisotropy"] == .5
    reset = decode(msgpack.packb(dict(cameras={}, tactile=second), use_bin_type=True))
    assert reset["tactile"]["left"]["marker_displacement_px"] == 0.
    assert reset["tactile"]["left"]["marker_coherence"] == 0.


def test_missing_signal_does_not_become_a_contact_or_a_zero_reading():
    sample = {"far_mm": 34., "pads": {"left": {"depth_mm": 0.},
        "right": {"depth_mm": np.nan, "delta": np.array([1., np.nan], '<f4').tobytes()}}}
    frame = decode(msgpack.packb(dict(cameras={}, tactile=sample), use_bin_type=True))
    for pad in public_pads(frame, "features").values():
        assert pad.pop("png_bytes") == 0
        assert set(pad.values()) == {None}
