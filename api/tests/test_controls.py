"""Printer controls relayed to uckprint: validation, caps from the profile, console replies."""
import time



def test_limits_from_profile(tmp_path):
    import json
    from types import SimpleNamespace
    from uckslice.controls import limits
    d = tmp_path / "printers" / "ender5"
    d.mkdir(parents=True)
    (d / "machine.json").write_text(json.dumps({"_limits": {"nozzle_max_c": 275, "bed_max_c": 110}}))
    st = SimpleNamespace(s=SimpleNamespace(profiles_dir=tmp_path))
    assert limits(st, "ender5") == {"nozzle_max_c": 260, "bed_max_c": 110, "retract_max_mm": 1.5}  # max - 15 margin
    assert limits(st, "a350") == {"nozzle_max_c": 250, "bed_max_c": 100, "retract_max_mm": 1.5}  # no profile


def test_control_info_caps_and_presets(client):
    r = client.get("/api/printers/ender5/controls").json()
    assert r["nozzle_max_c"] == 250 and r["extrude_min_c"] == 170  # the test profiles carry no _limits
    pla = next(p for p in r["presets"] if p["filament"] == "pla")
    assert 180 <= pla["nozzle"] <= 230 and pla["bed"] >= 0


def test_controls_relay_and_validate(client, uckprint):
    ok = [{"action": "home", "axes": ["x", "y"]}, {"action": "set_temperature", "heater": "tool0", "target": 210},
          {"action": "cooldown"}, {"action": "move", "z": 0.1, "speed_mm_s": 5}, {"action": "extrude", "length_mm": -1.5},
          {"action": "fan", "speed": 0.5}, {"action": "motors_off"}, {"action": "emergency_stop"},
          {"action": "connect"}]
    for b in ok:
        assert client.post("/api/printers/ender5/control", json=b).status_code == 202, b
    assert [c[1]["action"] for c in uckprint.controls] == [b["action"] for b in ok]
    assert uckprint.controls[3][1] == {"action": "move", "x": 0, "y": 0, "z": 0.1, "speed_mm_s": 5}
    bad = [{"action": "set_temperature", "heater": "tool0", "target": 255},  # over the cap
           {"action": "move"}, {"action": "fan", "speed": 2}, {"action": "extrude", "length_mm": 500},
           {"action": "extrude", "length_mm": -2},  # over the hotend's retract cap
           {"action": "jump"}, {"action": "home", "axes": ["e"]}]
    for b in bad:
        assert client.post("/api/printers/ender5/control", json=b).status_code == 422, b
    assert client.post("/api/printers/nope/control", json={"action": "cooldown"}).status_code == 404


def test_motion_refused_while_printing(client, uckprint):
    uckprint.pstate["ender5"] = "printing"
    r = client.post("/api/printers/ender5/control", json={"action": "move", "x": 10})
    assert r.status_code == 409 and "printing" in r.json()["detail"]
    assert client.post("/api/printers/ender5/control", json={"action": "fan", "speed": 1}).status_code == 202


def test_gcode_console_and_replies(client, uckprint):
    r = client.post("/api/printers/ender5/gcode", json={"lines": ["QUERY_ENDSTOPS", "  "]})
    assert r.status_code == 202 and uckprint.gcodes == [("ender5", {"lines": ["QUERY_ENDSTOPS"],
                                                                     "while_printing": False})]
    since = r.json()["at"]
    client.app.state.watcher.handle("printer.console", {"printer": "ender5", "line": "x:open y:open z:TRIGGERED"})
    client.app.state.watcher.handle("printer.console", {"printer": "a350", "line": "other"})
    lines = client.get(f"/api/printers/ender5/console?since={since}").json()["lines"]
    assert [x["line"] for x in lines] == ["x:open y:open z:TRIGGERED"]
    assert client.get(f"/api/printers/ender5/console?since={time.time() + 1}").json()["lines"] == []
    assert client.post("/api/printers/ender5/gcode", json={"lines": []}).status_code == 422


def test_queue_pause_resume(client, uckprint):
    assert client.post("/api/printers/ender5/queue/pause").status_code == 202
    assert client.post("/api/printers/ender5/queue/resume").status_code == 202
    assert uckprint.queue_ops == [("ender5", "pause"), ("ender5", "resume")]
    assert client.post("/api/printers/ender5/queue/explode").status_code == 422


def test_unload_is_a_tip_push_then_one_fast_pull(client, uckprint):
    assert client.post("/api/printers/ender5/control", json={"action": "unload"}).status_code == 202
    assert [c[1] for c in uckprint.controls] == [{"action": "extrude", "length_mm": 10, "speed_mm_s": 5},
                                                 {"action": "extrude", "length_mm": -80, "speed_mm_s": 40}]


def test_light(client, uckprint):
    assert client.post("/api/printers/ender5/control", json={"action": "light", "on": True}).status_code == 202
    assert uckprint.controls[-1][1] == {"action": "light", "on": True, "brightness": 1, "color": "#ffffff"}
    b = {"action": "light", "on": True, "brightness": 0.4, "color": "#ffcc88"}
    assert client.post("/api/printers/ender5/control", json=b).status_code == 202
    for bad in ({"action": "light"}, {"action": "light", "on": True, "brightness": 2},
                {"action": "light", "on": True, "color": "red"}):
        assert client.post("/api/printers/ender5/control", json=bad).status_code == 422, bad
    uckprint.pstate["ender5"] = "printing"  # allowed while printing
    assert client.post("/api/printers/ender5/control", json={"action": "light", "on": False}).status_code == 202
