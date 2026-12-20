import os
import stat
import time

import httpx
import respx
from pywebpush import WebPushException

from uckslice import push as pushmod
from uckslice.octoprint_events import OctoPrintWatcher

SUB = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "BPkey", "auth": "authkey"}}


class Sent(list):
    pass


def capture(monkeypatch, fail_status=None):
    sent = Sent()

    def fake(info, data=None, **kw):
        if fail_status:
            class R:
                status_code = fail_status
            raise WebPushException("gone", response=R())
        sent.append((info["endpoint"], data, kw))

    monkeypatch.setattr(pushmod, "webpush", fake)
    return sent


def wait_for(cond, t=5):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_vapid_generated_once_and_env_override(client, settings, monkeypatch):
    f = settings.data_dir / "vapid_private.pem"
    assert f.exists() and stat.S_IMODE(os.stat(f).st_mode) == 0o600
    k1 = client.get("/api/push/vapid-public-key").json()["public_key"]
    assert len(k1) == 87  # 65-byte uncompressed point, base64url
    again = pushmod.VapidKeys(f)
    assert again.public_key == k1
    other = pushmod.VapidKeys(settings.data_dir / "x.pem", env_key=f.read_text())
    assert other.public_key == k1
    assert not (settings.data_dir / "x.pem").exists()


def test_subscribe_prefs_unsubscribe(client):
    r = client.post("/api/push/subscribe", json={"subscription": SUB, "prefs": {"print_paused": False, "bogus": True}})
    assert r.status_code == 200 and r.json()["prefs"]["print_paused"] is False
    assert "bogus" not in r.json()["prefs"] and r.json()["prefs"]["slice_finished"] is True
    ep = SUB["endpoint"]
    r = client.put("/api/push/prefs", json={"endpoint": ep, "prefs": {"slice_failed": False}})
    assert r.json()["prefs"]["slice_failed"] is False and r.json()["prefs"]["print_paused"] is False
    assert client.post("/api/push/status", json={"endpoint": ep}).json()["subscribed"] is True
    assert client.put("/api/push/prefs", json={"endpoint": "nope", "prefs": {}}).status_code == 404
    assert client.post("/api/push/unsubscribe", json={"endpoint": ep}).status_code == 204
    assert client.post("/api/push/status", json={"endpoint": ep}).json() == {"subscribed": False, "prefs": None}


def test_test_endpoint_sends(client, monkeypatch):
    sent = capture(monkeypatch)
    client.post("/api/push/subscribe", json={"subscription": SUB})
    assert client.post("/api/push/test", json={"endpoint": SUB["endpoint"]}).status_code == 200
    assert wait_for(lambda: len(sent) == 1)
    assert sent[0][2]["vapid_claims"]["sub"].startswith("mailto:")
    assert client.post("/api/push/test", json={"endpoint": "x"}).status_code == 404


def test_dead_subscription_pruned(client, monkeypatch):
    capture(monkeypatch, fail_status=410)
    client.post("/api/push/subscribe", json={"subscription": SUB})
    client.post("/api/push/test", json={"endpoint": SUB["endpoint"]})
    assert client.post("/api/push/status", json={"endpoint": SUB["endpoint"]}).json()["subscribed"] is False


def test_slice_events_notify_respecting_prefs(client, monkeypatch):
    sent = capture(monkeypatch)
    client.post("/api/push/subscribe", json={"subscription": SUB, "prefs": {"slice_failed": False}})
    files = {"model": ("cube.stl", b"solid x\nendsolid", "model/stl")}
    form = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    jid = client.post("/api/jobs", files=files, data=form).json()["id"]
    assert wait_for(lambda: client.get(f"/api/jobs/{jid}").json()["status"] in ("done", "failed"))
    st = client.get(f"/api/jobs/{jid}").json()["status"]
    if st == "done":
        assert wait_for(lambda: any('"slice_finished"' in d for _, d, _ in sent))
    else:  # failed events are disabled in prefs
        time.sleep(0.3)
        assert not sent


def test_upload_done_notifies(client, monkeypatch, tmp_path):
    sent = capture(monkeypatch)
    client.post("/api/push/subscribe", json={"subscription": SUB, "prefs": {"upload_done": True}})
    client.put("/api/printers/ender5", json={"api_key": "K"})
    form = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    jid = client.post("/api/jobs", files={"model": ("cube.stl", b"x", "model/stl")}, data=form).json()["id"]
    wait_for(lambda: client.get(f"/api/jobs/{jid}").json()["status"] == "done")
    sent.clear()
    with respx.mock:
        respx.post("http://ender5/api/files/local").mock(return_value=httpx.Response(201, json={}))
        assert client.post(f"/api/jobs/{jid}/send").status_code == 202
        assert wait_for(lambda: any('"upload_done"' in d for _, d, _ in sent))


def test_upload_failed_notifies_by_default(client, monkeypatch):
    sent = capture(monkeypatch)
    client.post("/api/push/subscribe", json={"subscription": SUB})
    client.put("/api/printers/ender5", json={"api_key": "K"})
    form = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    jid = client.post("/api/jobs", files={"model": ("cube.stl", b"x", "model/stl")}, data=form).json()["id"]
    wait_for(lambda: client.get(f"/api/jobs/{jid}").json()["status"] == "done")
    sent.clear()
    with respx.mock:
        respx.post("http://ender5/api/files/local").mock(return_value=httpx.Response(500))
        assert client.post(f"/api/jobs/{jid}/send").status_code == 202
        assert wait_for(lambda: any('"upload_failed"' in d for _, d, _ in sent))
    assert not any('"upload_done"' in d for _, d, _ in sent)


# --- watcher ---
def make_watcher(client, monkeypatch, enabled=True):
    sent = capture(monkeypatch)
    st = client.app.state
    st.push.sync = True
    st.push._pool = None
    client.post("/api/push/subscribe", json={"subscription": SUB, "prefs": {k: True for k in pushmod.EVENTS}})
    client.put("/api/printers/ender5", json={"api_key": "K"})
    w = OctoPrintWatcher(st.db, st.box, st.printers, st.push, interval=0.01, enabled=enabled)
    return w, sent


def octo(state_flags, completion=None):
    respx.get("http://ender5/api/printer").mock(return_value=httpx.Response(200, json={"state": {"flags": state_flags}}))
    respx.get("http://ender5/api/job").mock(return_value=httpx.Response(200, json={
        "job": {"file": {"name": "cube.gcode"}}, "progress": {"completion": completion}}))


IDLE = {"operational": True, "ready": True}
PRINTING = {"operational": True, "printing": True}
PAUSED = {"operational": True, "paused": True, "pausing": False}


def events(sent):
    import json
    return [json.loads(d)["event"] for _, d, _ in sent]


def run(client, monkeypatch, seq):
    w, sent = make_watcher(client, monkeypatch)
    with respx.mock:
        for flags, comp in seq:
            octo(flags, comp)
            w.poll_once()
    w.stop()
    return events(sent)


def test_defaults_primary_events_only(client):
    prefs = client.post("/api/push/subscribe", json={"subscription": SUB}).json()["prefs"]
    assert {k for k, v in prefs.items() if v} == {"slice_finished", "slice_failed", "print_finished", "print_failed",
                                                  "needs_reset", "operator_action_requested", "upload_failed"}


def test_watcher_reports_print_that_ended_during_restart(client, monkeypatch):
    w, sent = make_watcher(client, monkeypatch)
    with respx.mock:
        octo(PRINTING, 60)
        w.poll_once()
    st = client.app.state
    w2 = OctoPrintWatcher(st.db, st.box, st.printers, st.push)  # simulated restart
    with respx.mock:
        octo(IDLE, 100)
        w2.poll_once()
    assert events(sent) == ["print_finished", "needs_reset"]


def test_watcher_started_paused_finished(client, monkeypatch):
    assert run(client, monkeypatch, [(IDLE, None), (PRINTING, 0), (PRINTING, 50), (PAUSED, 50), (PRINTING, 50),
                                     (PRINTING, 100), (IDLE, 100)]) == ["print_started", "print_paused",
                                                                        "print_resumed", "print_finished", "needs_reset"]


def test_watcher_cancelled_is_failed(client, monkeypatch):
    assert run(client, monkeypatch, [(IDLE, None), (PRINTING, 10), (IDLE, 10)]) == ["print_started", "print_failed", "needs_reset"]


def test_watcher_baseline_does_not_notify(client, monkeypatch):
    assert run(client, monkeypatch, [(PRINTING, 40), (PRINTING, 41)]) == []


def test_watcher_noop_without_key_or_subscribers(client, monkeypatch):
    sent = capture(monkeypatch)
    st = client.app.state
    w = OctoPrintWatcher(st.db, st.box, st.printers, st.push)
    with respx.mock(assert_all_called=False) as m:
        route = m.get("http://ender5/api/printer")
        w.poll_once()  # no subscribers
        client.post("/api/push/subscribe", json={"subscription": SUB})
        w.poll_once()  # subscribers but no API key
        assert not route.called
    assert not sent


def test_watcher_disabled_does_not_start(client, monkeypatch):
    w, _ = make_watcher(client, monkeypatch, enabled=False)
    w.start()
    assert not w._thread.is_alive()


def test_print_end_callbacks_and_needs_reset(client, monkeypatch):
    w, sent = make_watcher(client, monkeypatch)
    got = []
    w.on_print_end(lambda pid, outcome: got.append((pid, outcome)))
    w.on_print_end(lambda pid, outcome: 1 / 0)  # a bad callback must not break the watcher
    with respx.mock:
        for flags, comp in [(IDLE, None), (PRINTING, 5), ({"operational": True, "cancelling": True}, 5), (IDLE, 5),
                            (PRINTING, 1), (PRINTING, 100), (IDLE, 100), (PRINTING, 1), (PRINTING, 30), (IDLE, 30)]:
            octo(flags, comp)
            w.poll_once()
    assert got == [("ender5", "cancelled"), ("ender5", "finished"), ("ender5", "failed")]
    assert events(sent).count("needs_reset") == 3


def test_notify_module_routes_and_never_raises(client, monkeypatch):
    from uckslice import notify as n
    sent = capture(monkeypatch)
    client.app.state.push.sync = True
    client.app.state.push._pool = None
    client.post("/api/push/subscribe", json={"subscription": SUB})
    n.notify("operator_action_requested", {"title": "Ender 5: load PETG 0.4", "body": "0.4 nozzle"})
    assert "Ender 5: load PETG" in sent[0][1]
    n.notify("nonsense", {})
    n.notify("needs_reset", None)  # type: ignore[arg-type]
