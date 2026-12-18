"""The diagnostic must observe existing reads without refreshing Isaac Lab's cache."""
import json
from types import SimpleNamespace
import sys
from unittest.mock import Mock

import numpy as np

from simulator.physics_trace import attach


class Tensor:
    def __init__(self, values):
        self.values = values

    def detach(self):
        return self

    def cpu(self):
        return self

    def flatten(self):
        return self

    def tolist(self):
        return self.values


def test_trace_does_not_add_sensor_or_physics_queries(tmp_path, monkeypatch):
    builtin = SimpleNamespace(is_constrained=1, is_fixed=2)
    monkeypatch.setitem(sys.modules, "uipc", SimpleNamespace(builtin=builtin))
    view = Mock()
    robot = SimpleNamespace(
        root_physx_view=view,
        data=SimpleNamespace(joint_pos_target=[Tensor([.03, .004, .004])],
                             joint_vel_target=[Tensor([0, 0, 0])]))
    arm = SimpleNamespace(robot=robot, _arm_ids=[0], _gripper_ids=[1, 2],
                          gripper_open_qpos=.039, get_gripper_qpos=Mock(return_value=.005),
                          set_arm=Mock(), set_gripper=Mock())
    sensor = SimpleNamespace(get_min_depth=Mock(return_value=Tensor([28.6, 28.4])))
    block = Mock()
    block.geo_slot_list = [Mock()]
    block.geo_slot_list[0].geometry.return_value.instances.return_value.find.return_value = None
    block.get_pose.return_value.p = np.array([0, 0, .02])
    render = Mock()
    task = SimpleNamespace(_robot_manager=arm, _tactile_manager=sensor, block=block,
                           uipc_sim=SimpleNamespace(uipc_objects=[]), _update_render=render,
                           step_count=10, last_render=10, physics_dt=1/120,
                           cfg=SimpleNamespace(decimation=1, render_frequency=6))

    def advance():
        task.step_count += 1

    def close():
        assert arm.get_gripper_qpos() == .005
        sensor.get_min_depth()
        arm.set_gripper(.004)
        task._step()
        return "complete"

    task._step = advance
    server = SimpleNamespace(_TASK=task, _sim_move=Mock(), _sim_move_delta=Mock(),
                             _sim_gripper=close, _sim_reset=Mock())
    read_q, read_depth = arm.get_gripper_qpos, sensor.get_min_depth
    attach(server, tmp_path)
    assert server._sim_gripper() == "complete"
    read_q.assert_called_once()
    read_depth.assert_called_once()
    view.get_dof_positions.assert_not_called()
    render.assert_not_called()
    rows = list(map(json.loads, (tmp_path/"physics.private.jsonl").read_text().splitlines()))
    assert [r["event"] for r in rows] == ["config", "begin", "joint_read", "step", "end"]
    assert rows[2]["q"] == .005
    assert rows[3]["step"] == 11
    assert rows[3]["set"] == ["gripper"]
    assert rows[3]["target"][1] == .004
    assert rows[3]["block_xyz"] == [0, 0, .02]
