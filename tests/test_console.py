import copy
import json
import struct
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import cv2
from fastapi.testclient import TestClient
import numpy as np
import pytest

from backend.actions.controller import Conflict, Controller
from backend.actions.geometry import back_project, motion_plan, preview_point
from backend.api.server import create_app, pack
from backend.adapters.capx import CapX
from backend.cameras.stream import public_frame
from backend.cameras.tactile import FEATURES, SIDES, decode_pads
from backend.recorder.episode import Episode
from backend.tasks import CLASSIFIERS, TASKS, scene_names, task_config
from simulator.headless import native_verdict

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "configs/weight_classify.json").read_text())
BASE = "/api/v1/"
AUTH = {"Authorization":"Bearer test-key"}


def sample():
    cam = dict(jpeg=b"test-jpeg", width=7, height=7, depth=np.full((7, 7), .3),
               intrinsics=[[100,0,3],[0,100,3],[0,0,1]], pos_w=[.43,.06,.32],
               quat_w_ros=[0,1,0,0])
    return dict(seq=7, step=10, dt=1/120, stride=6, wall=10., position=[.4,0,.2],
                centre=[.4,0,.069], grip=.5, quaternion_wxyz=[0,1,0,0],
                cameras=dict(head=cam, wrist=copy.deepcopy(cam)), base=[0,0,0],
                base_q=[1,0,0,0], private="hidden", tactile={"truth":"secret"})


def test_project_calibration_same_frame_and_offset():
    f = sample()
    np.testing.assert_allclose(back_project(f, "head", 3, 3), [.43,.06,.02])
    f["cameras"]["wrist"]["pos_w"][0] += .02
    f["base"][1] = .01
    p = preview_point(f, CFG, "wrist", 3, 3)
    np.testing.assert_allclose(p["pose"]["position"], [.45,.05,.191])
    p["id"] = "pick"
    segments = motion_plan("move_to_point", {"preview_id":"pick"}, f, CFG, p)
    assert len(segments) == 3
    assert segments[0][1]["position"][2] > f["position"][2]
    assert segments[0][1]["position"][2] == segments[1][1]["position"][2]
    f["seq"] += 1
    with pytest.raises(ValueError):
        motion_plan("move_to_point", {"preview_id":"pick"}, f, CFG, p)


@pytest.mark.parametrize("bad", [0., -.1, np.nan, np.inf, .5])
def test_invalid_depth(bad):
    f = sample()
    f["cameras"]["head"]["depth"][3,3] = bad
    with pytest.raises(ValueError):
        back_project(f, "head", 3, 3)


def test_uncalibrated_and_edge():
    f = sample()
    for name, x in (("head",0),("head",1.5),("missing",4)):
        with pytest.raises(ValueError):
            back_project(f,name,x,3)
    del f["cameras"]["wrist"]["depth"]
    assert not public_frame(f)["cameras"]["wrist"]["selectable"]
    with pytest.raises(ValueError):
        back_project(f,"wrist",4,3)


def test_in_place_rotation_and_limits():
    f = sample()
    route, body = motion_plan("rotate_ee", {"axis":"y", "angle_rad":.2},f,CFG,None)[0]
    assert route == "/move"
    np.testing.assert_allclose(body["position"],f["position"],atol=1e-10)
    assert body["quaternion_wxyz"] != f["quaternion_wxyz"]
    for name, arg in (("move_delta",{"dz":.001}), ("move_delta",{"dz":-.07}),
                      ("move_delta",{"dx":float("inf")}), ("goto_pose",{"position":[0,0,0]}),
                      ("open_gripper",{"position":2}), ("move_delta",{"drx":.51}),
                      ("get_object_pose",{}), ("close_gripper", {"force_threshold":-1})):
        with pytest.raises(ValueError):
            motion_plan(name, arg, f, CFG, None)


def test_no_privileged_material_in_packet():
    f = sample()
    binary = pack({"frame":public_frame(f)}, f)
    n, nhead = struct.unpack("!II",binary[:8])
    assert nhead == 9 and json.loads(binary[8:n+8])["frame"]["seq"] == 7
    assert not any(k in binary for k in (b"private",b"tactile",b"secret",b"depth",b"truth",b"pos_w"))


class Log:
    def __init__(self, root, config):
        self.config = config
        self.closed = False
        self.events = []
    def frame(self, *args):
        pass
    def action(self, msg):
        self.events.append(msg.copy())
    def close(self, result):
        self.closed, self.result = True, result


class Sim:
    limit = 300
    connected = True
    failed = False
    timeout = False

    def __init__(self):
        self.stream = self
        self.f = sample()
        self.done = threading.Event()
        self.calls = []
        self.gate = threading.Event()
        self.gate.set()
    def check(self):
        pass
    def start(self):
        pass
    def sync(self):
        self.f["seq"] += 1
        return copy.deepcopy(self.f)
    def reset(self, seed):
        self.f = sample()
        return self.sync()
    def execute(self, name, body):
        self.calls.append(name)
        self.gate.wait(2)
        if self.timeout:
            raise TimeoutError()
        if name == "/move":
            self.f["position"] = body["position"]
            self.f["quaternion_wxyz"] = body["quaternion_wxyz"]
        if name == "/move_delta":
            for i, axis in enumerate(("dx", "dy", "dz")):
                self.f["position"][i] += body[axis]
                self.f["centre"][i] += body[axis]
        self.f["step"] += 6
        return not self.failed, self.sync()
    def score(self):
        return False


@pytest.fixture
def api(tmp_path):
    ctrl = Controller(CFG,Sim(),tmp_path,writer=Log,gpu=2)
    ctrl.start(1)
    with TestClient(create_app(ctrl, "test-key")) as c:
        c.headers.update(AUTH)
        yield ctrl,c


def test_session_gpu_matches_recording(api):
    ctrl, client = api
    assert client.get("/api/v1/state").json()["gpu"] == ctrl.record.config["gpu"] == 2


@pytest.mark.parametrize("mode", ["off", "raw", "features"])
def test_tactile_session_is_fixed_across_http_ws_and_recording(tmp_path, monkeypatch, mode):
    sim = Sim()
    pads = {side: dict(rgb=np.arange(36, dtype='u1').tobytes(), width=4, height=3,
                       delta=np.array([[sign, 0]], "<f4").tobytes(), depth_mm=28.5)
            for side, sign in zip(SIDES, (1, -1))}
    private = decode_pads(dict(pads=pads, far_mm=34.))
    sim.f["tactile"] = private
    for pad in private.values():
        pad.update(truth="classified", marker="hidden", weight_label="secret")
    ctrl = Controller(CFG, sim, tmp_path, writer=Episode, gpu=7, tactile_mode=mode)
    monkeypatch.setattr("backend.recorder.episode.subprocess.Popen", Mock())
    ctrl.start(42)
    ctrl.update_view(dict(primary="head", step=5, angle=5, tactile_mode="features"))
    with TestClient(create_app(ctrl, "test-key"), headers=AUTH) as c:
        assert c.get(BASE+"capabilities").json()["tactile_mode"] == mode
        assert c.get(BASE+"tactile").status_code == 404
        state = c.get(BASE+"state").json()
        assert state["tactile_mode"] == mode
        with c.websocket_connect(BASE+"stream") as ws:
            ws.send_text("test-key")
            assert "controller" in ws.receive_json()
            packet = ws.receive_bytes()
        size, head = struct.unpack("!II", packet[:8])
        assert json.loads(packet[8:8+size]) == state
        assert head == len(b"test-jpeg")
        expected = b"test-jpeg" * 2
        assert not any(k in packet for k in (b"truth", b"secret", b"classified", b"hidden"))
        if mode == "off":
            assert "tactile" not in state["frame"]
        else:
            for side in SIDES:
                pad = state["frame"]["tactile"][side]
                fields = {"depth_mm", "png_bytes"}
                if mode == "features":
                    fields.update(FEATURES)
                    assert pad["marker_shear_dx"] == (1 if side == "left" else -1)
                assert set(pad) == fields
                assert pad["png_bytes"] == len(private[side]["png"])
                expected += private[side]["png"]
        assert packet[8+size:] == expected
    directory = tmp_path / ctrl.episode
    for name in ("config.json", "result.json"):
        assert json.loads((directory / name).read_text())["tactile_mode"] == mode
    recorded = (directory / "states.jsonl").read_text()
    assert "classified" not in recorded
    for field in FEATURES:
        assert (field in recorded) == (mode == "features")
    for side in SIDES:
        path = directory / ".frames" / f"{ctrl.frame['seq']}-{side}.png"
        assert path.exists() == (mode != "off")
        if path.exists():
            rgb = cv2.imread(str(path))[:, :, ::-1]
            assert rgb.tobytes() == pads[side]["rgb"]


def test_missing_initial_pads_prevent_silent_fallback_to_vision(tmp_path):
    ctrl = Controller(CFG, Sim(), tmp_path, writer=Log, gpu=7, tactile_mode="raw")
    with pytest.raises(RuntimeError, match="GelSight"):
        ctrl.start(42)
    assert not ctrl.sim.calls


def test_pose_lookup_modes_reject_unlisted_objects_and_stale_frames(api):
    ctrl, c = api
    q = {"episode_id":ctrl.episode, "frame_seq":ctrl.frame["seq"], "object_name":"block"}
    assert c.post(BASE+"object_pose", json=q).status_code == 409
    assert c.post(BASE+"grasp_pose", json=q).status_code == 409
    ctrl.allow_geometry = True
    for obj in ("light_block", "heavy_block", "target", "b", "", "block&object_name=heavy_block"):
        assert c.post(BASE+"object_pose", json=dict(q,object_name=obj)).status_code == 422
    assert c.post(BASE+"grasp_pose", json=dict(q,object_name="blue_plate")).status_code == 422
    assert c.post(BASE+"grasp_pose", json=dict(q,frame_seq=5)).status_code == 409
    assert c.post(BASE+"object_pose", json=dict(q,episode_id="old")).status_code == 409
    assert c.post(BASE+"object_pose", json=dict(q,frame_seq=None)).status_code == 422
    assert not ctrl.status()["geometry_used"]
    assert ctrl.sim.calls == []


def test_geometry_is_measured_sanitized_and_cleared_by_motion(api):
    ctrl, c = api
    ctrl.allow_geometry = True
    ctrl.frame["base"] = [.01,.01,0]
    ctrl.sim.lookup = lambda name,grasp:dict(found=True, position=[.42,.011,.181],
        quaternion_wxyz=[0,1,0,0], bbox_extent=[.02,.03,.08],
        truth="private", tactile={"secret":42}, success=True)
    q = dict(episode_id=ctrl.episode,frame_seq=ctrl.frame["seq"],object_name="block")
    r=c.post(BASE+"object_pose",json=q).json()
    assert set(r)=={"kind","object_name","seq","position","quaternion_wxyz","bbox_extent"}
    np.testing.assert_allclose(r["position"],[.41,.001,.181])
    assert r["bbox_extent"]==[.02,.03,.08]
    g=c.post(BASE+"grasp_pose",json=q).json()
    assert set(g)=={"kind","object_name","seq","position","quaternion_wxyz","centre"}
    np.testing.assert_allclose(g["centre"],[.41,.001,.05])
    assert ctrl.status()["geometry"]==g
    assert not ctrl.sim.calls and ctrl.commands==0 and not ctrl.record.events
    assert c.post(BASE+"actions",json=move(ctrl)).status_code==202
    wait(ctrl,"READY")
    assert ctrl.status()["geometry"] is None and ctrl.status()["geometry_used"]
    old=ctrl.record
    assert c.post(BASE+"reset",json=dict(episode_id=ctrl.episode,seed=12,command_id="again")).status_code==202
    wait(ctrl,"READY")
    assert old.result["geometry_used"] and not ctrl.status()["geometry_used"]


def test_no_motion_or_leak_from_bad_scene_pose(api):
    ctrl, c = api
    ctrl.allow_geometry=True
    q=dict(episode_id=ctrl.episode,frame_seq=ctrl.frame["seq"],object_name="block")
    for result in (dict(found=False),dict(found=True,position=[1,2,float("inf")]),
                   dict(found=True,position=[.4,.1,.1],quaternion_wxyz=[0,0,0,0])):
        ctrl.sim.lookup=lambda *_:result
        assert c.post(BASE+"object_pose",json=q).status_code==422
    assert ctrl.status()["geometry"] is None and ctrl.commands==0


def test_numeric_plan_roundtrip_and_frame_guard(api):
    ctrl,c=api
    state=c.get(BASE+"ee_pose").json()
    assert state["position"] == [.4,0,.2] and state["centre"]==[.4,0,.069]
    p=dict(position=[.41,.01,.05],reference="centre",quaternion_wxyz=[0,1,0,0],z_approach=.04)
    cmd=dict(episode_id=ctrl.episode,frame_seq=state["frame_seq"],action="goto_pose",params=p)
    planned=c.post(BASE+"plan",json=cmd).json()
    np.testing.assert_allclose(planned["flange"],[.41,.01,.181])
    np.testing.assert_allclose(planned["centre"],p["position"])
    for changes in [dict(reference="world"),dict(z_approach=-.01),dict(z_approach=.30),
                    dict(position=[.41,0,.002]),dict(quaternion_wxyz=[0,2,0,0])]:
        invalid=dict(cmd,params=dict(p,**changes))
        assert c.post(BASE+"plan",json=invalid).status_code==422
        assert c.post(BASE+"actions",json=dict(invalid,command_id="bad")).status_code==422
    assert not ctrl.sim.calls and not ctrl.commands
    body=motion_plan("goto_pose",p,ctrl.frame,CFG,None)[0][1]
    assert body["z_approach"]==.04 and body["position"]==planned["flange"]
    assert c.post(BASE+"actions",json=dict(cmd,command_id="direct")).status_code==202
    wait(ctrl,"READY")
    assert ctrl.sim.calls==["/move"]
    assert c.post(BASE+"plan",json=cmd).status_code==409
    assert c.post(BASE+"actions",json=dict(cmd,command_id="stale")).status_code==409


def test_rotated_centre_uses_local_offset():
    f=sample()
    params=dict(position=[.41,.01,.16],reference="centre",
                quaternion_wxyz=[2**-.5,2**-.5,0,0])
    pose=motion_plan("goto_pose",params,f,CFG,None)[0][1]
    np.testing.assert_allclose(pose["position"],[.41,.141,.16])



@pytest.mark.parametrize("coord",["world","ee"])
def test_delta_plan_rotates_around_native_pivot(api,coord):
    ctrl,c=api
    params=dict(dy=.005,drz=.2,coord=coord)
    cmd=dict(episode_id=ctrl.episode,frame_seq=ctrl.frame["seq"],action="move_delta",params=params)
    result=c.post(BASE+"plan",json=cmd).json()
    cos,sin=np.cos(.2),np.sin(.2)
    xy=[.4*cos-.005*sin,.4*sin+.005*cos] if coord=="world" else [.4,-.005]
    np.testing.assert_allclose(result["flange"],[*xy,.2])
    np.testing.assert_allclose(result["centre"],[*xy,.069])
    for bad in (dict(dx=.101),dict(drz=.019),dict(dry=.51),dict(dry=.4),dict(coord="arm",dz=.01)):
        assert c.post(BASE+"plan",json=dict(cmd,params=bad)).status_code==422
    assert not ctrl.sim.calls


def test_missed_angular_delta_is_not_success(api):
    ctrl,c=api
    cmd=dict(move(ctrl),params=dict(drz=.05,coord="ee"))
    assert c.post(BASE+"actions",json=cmd).status_code==202
    wait(ctrl,"READY")
    assert ctrl.history[-1]["status"]=="FAILED"


def test_small_position_trim_requires_actual_motion(api):
    ctrl,c=api
    cmd=dict(move(ctrl),action="close_gripper",params={"position":.495})
    assert c.post(BASE+"actions",json=cmd).status_code==202
    wait(ctrl,"READY")
    assert ctrl.history[-1]["status"]=="FAILED"
    assert ctrl.history[-1]["grip"]==.5
    assert "Opening" in ctrl.history[-1]["note"]


@pytest.mark.parametrize("panel", ["move", "jog", "delta"])
def test_move_panel_preserves_shortcuts_and_numeric_fields(api, panel):
    ctrl, _ = api
    assert ctrl.status()["view"]["panel"] == "move"
    form = dict(dy=-2.5, drz=.06, coord="ee")
    ctrl.update_view(dict(primary="head", step=10, angle=15, depth=28.5, panel=panel, form=form))
    assert ctrl.status()["view"] == dict(primary="head", step=10, angle=15, depth=28.5,
                                        panel="move", form=form)
    assert ctrl.sim.calls == []


def test_recording_keeps_numeric_panel_and_no_arbitrary_fields(api):
    ctrl,c=api
    ctrl.update_view(dict(primary="wrist",step=10,depth=27,angle=5,panel="pose",
                          form=dict(px=412.5,reference="centre",coord="world",object="block",
                                    extra="secret",opening=True,qx=float("inf"))))
    assert ctrl.status()["view"]["form"]==dict(px=412.5,reference="centre",coord="world",object="block")
    assert ctrl.status()["view"]["panel"]=="pose"


def test_query_only_sends_public_names_to_private_adapter():
    client=object.__new__(CapX)
    client.task="weight_classify"
    client.rpc=lambda path,query:(path,query)
    assert client.lookup("block",True)==("/grasp_pose",{"object_name":"block","allow_ground_truth":True})
    assert client.lookup("blue_plate",False)==("/object_pose",{"object_name":"blue_plate","return_bbox_extent":True})
    for name in ("heavy_block","target","light",""):
        with pytest.raises(ValueError):
            client.lookup(name,False)



def wait(ctrl, expected):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if ctrl.status()["status"] == expected:
            return
        time.sleep(.01)
    raise AssertionError(ctrl.status())


def move(ctrl):
    return dict(episode_id=ctrl.episode,command_id="m1",action="move_delta",
                params={"dz":.005},frame_seq=ctrl.frame["seq"])


def test_single_flight_idempotency_and_stale_frame(api):
    ctrl,c = api
    ctrl.sim.gate.clear()
    cmd = move(ctrl)
    send = lambda body:c.post(BASE+"actions",json=body)
    assert send(cmd).status_code == 202
    assert send(cmd).status_code == 202
    assert send(dict(cmd,command_id="m2")).status_code == 409
    assert send(dict(cmd,params={"dx":.01})).status_code == 409
    ctrl.sim.gate.set()
    wait(ctrl,"READY")
    assert send(cmd).json()["status"] == "COMPLETED"
    assert send(dict(cmd,command_id="m3")).status_code == 409
    assert ctrl.sim.calls == ["/move_delta"]
    assert c.get(BASE+"actions/m1").json()["step"] == 16


def test_timeout_never_retried(api):
    ctrl,c = api
    ctrl.sim.timeout=True
    cmd=move(ctrl)
    assert c.post(BASE+"actions",json=cmd).status_code == 202
    wait(ctrl,"UNKNOWN")
    assert c.post(BASE+"actions",json=dict(cmd,command_id="next")).status_code == 409
    assert c.post(BASE+"reconcile",json=dict(episode_id=ctrl.episode,command_id="barrier")).status_code==202
    wait(ctrl,"READY")
    assert ctrl.sim.calls==["/move_delta"]
    assert c.get(BASE+"actions/m1").json()["status"]=="UNKNOWN"


def test_preview_and_abort_on_partial_failure(api):
    ctrl,c = api
    ctrl.sim.failed = True
    pick = c.post(BASE+"preview",json=dict(episode_id=ctrl.episode, frame_seq=ctrl.frame["seq"],
                                         x=3,y=3,camera="head")).json()
    cmd = dict(move(ctrl),action="move_to_point",params={"preview_id":pick["id"]})
    assert c.post(BASE+"actions",json=cmd).status_code==202
    wait(ctrl,"READY")
    assert ctrl.sim.calls == ["/move"]
    assert ctrl.pick is None and ctrl.history[-1]["status"] == "FAILED"


def test_finish_and_reset_are_separate(api):
    ctrl,c=api
    old,record=ctrl.episode,ctrl.record
    args=dict(episode_id=old,command_id="done")
    assert c.post(BASE+"finish",json=args).status_code == 202
    wait(ctrl,"FINISHED")
    assert record.result["completed"] is False
    assert "completed" not in c.get(BASE+"state").json()
    assert c.post(BASE+"actions",json=move(ctrl)).status_code==409
    assert c.post(BASE+"reset",json=dict(args,command_id="fresh",seed=12)).status_code==202
    wait(ctrl,"READY")
    assert ctrl.episode!=old and ctrl.seed==12 and not ctrl.history
    assert c.post(BASE+"actions",json=dict(move(ctrl),episode_id=old)).status_code==409


def test_session_and_browser_ownership(api):
    ctrl,c=api
    assert c.get(BASE+"state",headers={"Authorization":"invalid"}).status_code==401
    assert c.get(BASE+"state",headers={"Origin":"http://example.org"}).status_code==403
    assert c.get("/check_success").status_code==404
    with c.websocket_connect(BASE+"stream") as ws:
        ws.send_text("test-key")
        assert ws.receive_json()["controller"]
        assert ws.receive_bytes()
        assert c.post(BASE+"actions",json=move(ctrl)).status_code==409


def test_unverified_score_is_unknown():
    client = object.__new__(CapX)
    client.rpc = lambda *args: {"completed":False,"verified":False}
    assert client.score() is None


@pytest.mark.parametrize("task", TASKS)
def test_switch_and_public_controls(tmp_path, task):
    ctrl = Controller(task_config(task), Sim(), tmp_path, writer=Log, gpu=2, allow_geometry=True)
    ctrl.start(1)
    record, requests = ctrl.record, []
    with TestClient(create_app(ctrl, "test-key", requests.append), headers=AUTH) as c:
        options = dict(episode_id=ctrl.episode, frame_seq=ctrl.frame["seq"], seed=2, task=task,
                       tactile_mode="off", command_id="switch")
        caps = c.get(BASE+"capabilities").json()
        assert set(caps["tasks"]) == set(TASKS) and len(TASKS) == 7
        assert ("rotate_gripper" in caps["actions"]) == (task == "bulb_tightening")
        assert set(caps["grasps"]) <= set(caps["objects"]) == set(scene_names(task))
        assert c.post(BASE+"switch",json={**options,"task":"arm_shadow_piano"}).status_code == 422
        assert c.post(BASE+"switch",json={**options,"frame_seq":-1}).status_code == 409
        if task == "blind_pick_balls":
            ctrl.frame["cameras"]["observer"] = dict(ctrl.frame["cameras"]["head"], jpeg=b"private-xyz")
            state = ctrl.status()
            assert not state["frame"]["cameras"] and not state["geometry_available"]
            assert not caps["objects"] and not caps["grasps"]
            packet = pack(state,ctrl.frame)
            assert b"private-xyz" not in packet and b"test-jpeg" not in packet
            assert c.post(BASE+"preview",json=dict(episode_id=ctrl.episode,frame_seq=ctrl.frame["seq"],
                                                   camera="observer")).status_code == 422
        if task not in CLASSIFIERS:
            assert c.post(BASE+"reset",json={k:options[k] for k in ("episode_id","command_id","seed")}).status_code == 409
        assert c.post(BASE+"switch",json=options).status_code == 202
        if task in CLASSIFIERS:
            wait(ctrl,"READY")
            assert ctrl.seed == 2 and not requests
            options.update(episode_id=ctrl.episode, frame_seq=ctrl.frame["seq"], tactile_mode="raw", command_id="mode")
            record=ctrl.record
            assert c.post(BASE+"switch",json=options).status_code==202
        assert requests == [dict(task=task,seed=2,tactile_mode=options["tactile_mode"])]
        assert record.result["reason"]=="switched" and record.result["completed"] is None
        assert c.post(BASE+"switch",json=options).status_code==409


def test_turn_is_explicit():
    args = dict(angle_rad=-.25,steps=10)
    def plan(task="bulb_tightening", **extra):
        return motion_plan("rotate_gripper",{**args,**extra},sample(),task_config(task),None)
    assert plan()==[("/rotate_gripper",dict(object_name="light_bulb",**args))]
    for lead in (0,-.004,.006):
        assert plan(feed_lead_m=lead)[0][1]["feed_lead_m"]==lead
    for bad in (dict(task="tension_strap"),dict(steps=False),dict(steps=0),dict(feed_lead_m=np.nan),
                dict(angle_rad=0),dict(object_name="target")):
        with pytest.raises(ValueError):
            plan(**bad)


def test_blind_observer_is_only_a_host_recording(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.recorder.episode.subprocess.Popen",Mock())
    sim=Sim()
    sim.f["cameras"]={"observer":dict(jpeg=b"private-observer",width=640,height=480)}
    ctrl=Controller(task_config("blind_pick_balls"),sim,tmp_path,gpu=2)
    ctrl.start(0)
    ctrl.close()
    folder=tmp_path/ctrl.episode
    assert next((folder/".frames").glob("*-observer.jpg")).read_bytes()==b"private-observer"
    assert "observer" not in (folder/"states.jsonl").read_text()
    assert not list((folder/".frames").glob("*-wrist.jpg"))


def test_native_finish_and_same_pose(tmp_path):
    task = Mock()
    task.check_success.return_value=np.bool_(False)
    assert native_verdict(task,"bulb_tightening")==dict(verified=True,completed=False)
    task.finish_episode.assert_not_called()
    native_verdict(task,"tension_strap")
    task.finish_episode.assert_called_once()
    task.check_success.return_value=None
    with pytest.raises(ValueError):
        native_verdict(task,"weight_classify")
    sim=Sim()
    sim.f.update(physics_step=7,time_seconds=1.)
    ctrl=Controller(task_config("tension_strap"),sim,tmp_path,writer=Log,gpu=2)
    ctrl.start(2)
    for i in (1,2):
        sim.gate.clear()
        sim.f.update(physics_step=7+41*i,time_seconds=1.+.2*i)
        ctrl.update_view(dict(interaction=True,episode_id=ctrl.episode))
        args=dict(command_id=str(i),episode_id=ctrl.episode,frame_seq=ctrl.frame["seq"])
        ctrl.submit(dict(**args,action="goto_pose",params=dict(position=[.4,0,.2],quaternion_wxyz=[0,1,0,0])))
        with pytest.raises(Conflict):
            ctrl.switch(dict(**args,task="weight_classify",seed=1,tactile_mode="off"),Mock())
        sim.gate.set()
        wait(ctrl,"READY")
    assert sim.calls==["/move","/move"]
    ctrl.submit(dict(episode_id=ctrl.episode,command_id="end"),"finish")
    wait(ctrl,"FINISHED")
    result=ctrl.record.result
    assert result["physics_steps"]==82 and result["sim_time_s"]==.4
    assert result["action_requests"]==result["ui_interactions"]==2
    assert result["verified"] and result["completed"] is False


@pytest.mark.parametrize("axis", ("dx", "dy", "dz"))
@pytest.mark.parametrize("sign", (-1, 1))
def test_translation_reports_measured_centre(api, axis, sign):
    ctrl, c = api
    args = dict(move(ctrl), params={axis: sign * .01})
    assert c.post(BASE+"actions", json=args).status_code == 202
    wait(ctrl, "READY")
    rc = c.get(BASE+"actions/m1").json()
    assert rc["status"] == "COMPLETED"
    assert rc["grip"] == .5
    np.testing.assert_allclose(rc["centre_delta_m"], [
        args["params"].get(key, 0) for key in ("dx", "dy", "dz")
    ])


def test_two_mm_command_without_motion_fails(api):
    ctrl, c = api
    ctrl.sim.execute = lambda *_: (True, ctrl.sim.sync())
    assert c.post(BASE+"actions", json=dict(move(ctrl), params={"dx":.002})).status_code == 202
    wait(ctrl, "READY")
    assert ctrl.history[-1]["status"] == "FAILED"
    assert ctrl.history[-1]["centre_delta_m"] == [0, 0, 0]


def test_reset_timeout_cannot_reuse_episode(api):
    ctrl, c = api
    def timeout(_):
        raise TimeoutError()
    ctrl.sim.reset = timeout
    args = dict(episode_id=ctrl.episode, command_id="reset1", seed=7)
    assert c.post(BASE+"reset", json=args).status_code == 202
    wait(ctrl, "ERROR")
    assert c.post(BASE+"reconcile", json=dict(episode_id=ctrl.episode, command_id="verify")).status_code == 409
    assert c.post(BASE+"actions", json=move(ctrl)).status_code == 409


def test_close_depths_reach_native_service(api):
    ctrl, c = api
    sent = []
    original = ctrl.sim.execute

    def capture(route, payload):
        sent.append((route, payload))
        return original(route, payload)

    ctrl.sim.execute = capture
    for i, target in enumerate([28.5, 28.5, 27.0]):
        params = {"use_adaptive_grasp": True, "force_threshold": target}
        cmd = dict(move(ctrl), action="close_gripper", params=params, command_id=f"c{i}")
        assert c.post(BASE+"actions", json=cmd).status_code == 202
        wait(ctrl, "READY")
        assert sent[i] == ("/gripper", {"action": "close", **params})
        assert ctrl.status()["view"]["depth"] == target
    assert motion_plan("close_gripper", {}, ctrl.frame, CFG, None)[0][1]["force_threshold"] == 26
    assert motion_plan("close_gripper", {"position":.1}, ctrl.frame, CFG, None)[0][1] == {
        "action":"close", "position":.1, "use_adaptive_grasp":False
    }


@pytest.mark.parametrize("params", [
    {"force_threshold": True}, {"force_threshold": 34}, {"force_threshold": 0},
    {"force_threshold": 27, "use_adaptive_grasp": False},
    {"use_adaptive_grasp": "true"}, {"use_adaptive_grasp": 1}, {"press_force_N": 7},
])
def test_invalid_close_target(api, params):
    ctrl, c = api
    cmd = dict(move(ctrl), action="close_gripper", params=params)
    assert c.post(BASE+"actions", json=cmd).status_code == 422
    assert not ctrl.sim.calls
