import os
import stat
import time

import httpx
from pywebpush import WebPushException

from uckslice import push as pushmod
from uckslice.uckprint_events import UckprintWatcher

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


def test_upload_done_notifies(client, monkeypatch, tmp_path, uckprint):
    sent = capture(monkeypatch)
    client.post("/api/push/subscribe", json={"subscription": SUB, "prefs": {"upload_done": True}})
    form = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    jid = client.post("/api/jobs", files={"model": ("cube.stl", b"x", "model/stl")}, data=form).json()["id"]
    wait_for(lambda: client.get(f"/api/jobs/{jid}").json()["status"] == "done")
    sent.clear()
    assert client.post(f"/api/jobs/{jid}/send").status_code == 202
    assert wait_for(lambda: any('"upload_done"' in d for _, d, _ in sent))


def test_upload_failed_notifies_by_default(client, monkeypatch, uckprint):
    sent = capture(monkeypatch)
    client.post("/api/push/subscribe", json={"subscription": SUB})
    form = {"printer": "ender5", "nozzle": "0.4", "filament": "pla"}
    jid = client.post("/api/jobs", files={"model": ("cube.stl", b"x", "model/stl")}, data=form).json()["id"]
    wait_for(lambda: client.get(f"/api/jobs/{jid}").json()["status"] == "done")
    sent.clear()
    uckprint.fail_submit = httpx.Response(503, text="busy")
    assert client.post(f"/api/jobs/{jid}/send").status_code == 202
    assert wait_for(lambda: any('"upload_failed"' in d for _, d, _ in sent))
    assert not any('"upload_done"' in d for _, d, _ in sent)


# --- watcher (uckprint GET /events) ---
def make_watcher(client, monkeypatch):
    sent = capture(monkeypatch)
    st = client.app.state
    st.push.sync = True
    st.push._pool = None
    client.post("/api/push/subscribe", json={"subscription": SUB, "prefs": {k: True for k in pushmod.EVENTS}})
    return UckprintWatcher(st.db, st.uckprint, st.printers, st.push), sent


def events(sent):
    import json
    return [json.loads(d)["event"] for _, d, _ in sent]


def bodies(sent):
    import json
    return [(json.loads(d)["title"], json.loads(d)["body"]) for _, d, _ in sent]


def state(frm, to, **kw):
    return {"job_id": "j_1", "printer": "ender5", "from": frm, "to": to, "source_ref": "other:1", **kw}


def test_defaults_primary_events_only(client):
    prefs = client.post("/api/push/subscribe", json={"subscription": SUB}).json()["prefs"]
    assert {k for k, v in prefs.items() if v} == {"slice_finished", "slice_failed", "print_finished", "print_failed",
                                                  "needs_reset", "operator_action_requested", "upload_failed",
                                                  "filament_swap"}


def test_watcher_started_paused_resumed_finished(client, monkeypatch, uckprint):
    w, sent = make_watcher(client, monkeypatch)
    uckprint.jobs["j_1"] = {"id": "j_1", "name": "benchy"}
    for frm, to in [("held", "queued"), ("queued", "starting"), ("starting", "printing"), ("printing", "pausing"),
                    ("pausing", "paused"), ("paused", "printing"), ("printing", "completed")]:
        w.handle("job.state", state(frm, to))
    w.handle("printer.status", {"printer": "ender5"})  # ignored
    assert events(sent) == ["print_started", "print_paused", "print_resumed", "print_finished", "needs_reset"]
    assert bodies(sent)[0] == ("Print started on Creality Ender 5", "benchy")
    assert bodies(sent)[-1] == ("Creality Ender 5 needs reset", "Creality Ender 5 finished: clear the bed")


def test_watcher_filament_swap(client, monkeypatch, uckprint):
    """uckprint >= 0.7: an overprint job waits at a colour swap; the swap's end (filament_swap null) says nothing."""
    w, sent = make_watcher(client, monkeypatch)
    w.handle("job.filament_swap", {"job_id": "j_1", "printer": "ender5",
                                   "filament_swap": {"color": "water-petg", "index": 1, "count": 2}})
    w.handle("job.filament_swap", {"job_id": "j_1", "printer": "ender5", "filament_swap": None})
    assert events(sent) == ["filament_swap"]
    assert bodies(sent)[0][0] == "Load water-petg on Creality Ender 5 (swap 1 of 2)"


def test_watcher_cancelled_and_failed(client, monkeypatch, uckprint):
    w, sent = make_watcher(client, monkeypatch)
    w.handle("job.state", state("cancelling", "cancelled"))
    w.handle("job.state", state("printing", "failed"))
    w.handle("job.state", state("held", "cancelled"))  # never printed: nothing to clear
    assert events(sent) == ["print_failed", "needs_reset", "print_failed", "needs_reset"]
    assert bodies(sent)[0] == ("Print cancelled on Creality Ender 5", "print")  # unknown job -> "print"


def test_watcher_names_uckslice_jobs_from_the_db(client, monkeypatch, uckprint):
    w, sent = make_watcher(client, monkeypatch)
    jid = client.app.state.db.insert("INSERT INTO jobs(printer,status,model_name) VALUES('ender5','done','cube.stl') "
                                     "RETURNING id")
    w.handle("job.state", state("starting", "printing", source_ref=f"uckslice:{jid}"))
    assert bodies(sent) == [("Print started on Creality Ender 5", "cube.stl")]


SSE = ("id: 7\nevent: job.state\n"
       'data: {"job_id":"j_1","printer":"ender5","from":"starting","to":"printing","source_ref":"x:1"}\n\n'
       ": ping\n\n"
       "id: 8\nevent: job.state\n"
       'data: {"job_id":"j_1","printer":"ender5","from":"printing","to":"completed","source_ref":"x:1"}\n\n')


def test_watcher_follows_the_stream_and_resumes_with_last_event_id(client, monkeypatch, uckprint):

    w, sent = make_watcher(client, monkeypatch)
    seen_ids = []

    def stream(request):
        seen_ids.append(request.headers.get("last-event-id"))
        assert request.headers["accept"] == "text/event-stream"
        if len(seen_ids) > 1:
            w._stop.set()
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="")
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=SSE)

    uckprint.router.get(f"{uckprint.base}/events").mock(side_effect=stream)
    w.enabled = True
    w.start()
    assert wait_for(lambda: len(seen_ids) >= 2, t=10)
    w._thread.join(5)
    assert seen_ids == [None, "8"] and w.last_id == "8"
    assert events(sent) == ["print_started", "print_finished", "needs_reset"]


def test_watcher_disabled_without_token_or_flag(client):
    from uckslice.uckprint import Uckprint
    st = client.app.state
    assert not UckprintWatcher(st.db, Uckprint(None, None), st.printers, st.push).enabled
    w = UckprintWatcher(st.db, st.uckprint, st.printers, st.push, enabled=False)
    w.start()
    assert not w._thread.is_alive()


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
