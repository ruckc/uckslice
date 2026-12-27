"""Layer timelapses: TIMELAPSE_FRAME added at upload, only where the printer has the macro; rendered after the print."""
import io
import sys
import tarfile
import time

from tests.test_all import make_job, wait_done, wait_sent
from uckslice import timelapse

LAYERS = "".join(f";LAYER_CHANGE\n;Z:{z}\n;HEIGHT:0.2\nG1 E-1 F2400\nG1 Z{z}\nG92 E0\nG1 X10 Y10 E0.5\n"
                 for z in (0.2, 0.4, 0.6))


def test_inject_after_the_layer_change_gcode(tmp_path):
    src, dst = tmp_path / "a.gcode", tmp_path / "b.gcode"
    src.write_text("G28\n" + LAYERS + ";LAYER_CHANGE\n;Z:0.8\nG1 X1 Y1 E0.4\n")  # last: no G92, before extrusion
    assert timelapse.inject(src, dst) == 4
    out = dst.read_text().splitlines()
    assert out.count("TIMELAPSE_FRAME") == 4
    i = out.index("G92 E0")
    assert out[i + 1] == "TIMELAPSE_FRAME" and out[i - 2] == "G1 E-1 F2400"  # after the retract and Z move
    assert out[-2:] == ["TIMELAPSE_FRAME", "G1 X1 Y1 E0.4"]
    assert "RETRACT" not in dst.read_text()  # no extra retraction (Microswiss NG: 1.5 mm in all)


def test_timelapse_print_needs_the_macro(client, uckprint, monkeypatch, tmp_path):
    g = tmp_path / "layers.gcode"
    g.write_text(LAYERS)
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(g))
    jid = make_job(client)
    wait_done(client, jid)
    assert client.get(f"/api/jobs/{jid}/print-status").json()["timelapse_supported"] is False
    r = client.post(f"/api/jobs/{jid}/print", json={"confirm": True, "timelapse": True})
    assert r.status_code == 422 and "timelapse" in r.json()["detail"]
    assert not uckprint.uploads
    uckprint.timelapse_macro = True
    assert client.get(f"/api/jobs/{jid}/print-status").json()["timelapse_supported"] is True
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True, "timelapse": True}).status_code == 202
    assert wait_sent(client, jid)["send_status"] == "sent"
    assert uckprint.uploads[-1].content.count(b"TIMELAPSE_FRAME") == 3


def test_plain_print_has_no_frames(client, uckprint, monkeypatch, tmp_path):
    g = tmp_path / "layers.gcode"
    g.write_text(LAYERS)
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(g))
    uckprint.timelapse_macro = True
    assert client.get("/api/settings/timelapse").json() == {"always": True}  # on by default
    assert client.put("/api/settings/timelapse", json={"always": False}).json() == {"always": False}
    jid = make_job(client)
    wait_done(client, jid)
    assert client.get(f"/api/jobs/{jid}/print-status").json()["timelapse_always"] is False
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True}).status_code == 202
    wait_sent(client, jid)
    assert b"TIMELAPSE_FRAME" not in uckprint.uploads[-1].content


def test_global_setting_records_every_print_where_supported(client, uckprint, monkeypatch, tmp_path):
    g = tmp_path / "layers.gcode"
    g.write_text(LAYERS)
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(g))
    jid = make_job(client)
    wait_done(client, jid)
    assert client.post(f"/api/jobs/{jid}/print", json={"confirm": True}).status_code == 202  # no macro: plain
    wait_sent(client, jid)
    assert b"TIMELAPSE_FRAME" not in uckprint.uploads[-1].content
    uckprint.timelapse_macro = True
    jid2 = make_job(client)
    wait_done(client, jid2)
    assert client.post(f"/api/jobs/{jid2}/print", json={}).status_code == 202  # busy or idle, setting applies
    wait_sent(client, jid2)
    assert uckprint.uploads[-1].content.count(b"TIMELAPSE_FRAME") == 3


def test_render_stores_video_and_frees_the_pi(client, uckprint, tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for n in (1, 2, 3):
            data = b"\xff\xd8jpeg" + bytes([n])
            info = tarfile.TarInfo(f"{n:05d}.jpg")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    uckprint.timelapse_tar = buf.getvalue()
    ff = tmp_path / "ffmpeg"  # stands in for ffmpeg: checks the frame sequence, writes the output file
    ff.write_text(f"#!{sys.executable}\nimport sys, pathlib\na = sys.argv\n"
                  "seq = pathlib.Path(a[a.index('-i') + 1]).parent\n"
                  "assert sorted(p.name for p in seq.iterdir()) == ['00001.jpg', '00002.jpg', '00003.jpg']\n"
                  "pathlib.Path(a[-1]).write_bytes(b'mp4')\n")
    ff.chmod(0o755)
    st = client.app.state
    st.timelapse.ffmpeg = str(ff)
    pid = st.db.insert("INSERT INTO prints(printer, uckprint_job_id, outcome) VALUES (?,?,?) RETURNING id",
                       ("ender5", "j_tl", "completed"))
    assert client.get(f"/api/prints/{pid}/timelapse.mp4").status_code == 404
    assert client.post(f"/api/prints/{pid}/timelapse").status_code == 202
    for _ in range(100):
        row = st.db.one("SELECT timelapse FROM prints WHERE id=?", (pid,))
        if row["timelapse"] != "rendering":
            break
        time.sleep(0.05)
    assert row["timelapse"] == "ready", row
    r = client.get(f"/api/prints/{pid}/timelapse.mp4")
    assert r.status_code == 200 and r.content == b"mp4" and r.headers["content-type"] == "video/mp4"
    assert uckprint.timelapse_deleted == ["j_tl"]
    assert client.post(f"/api/prints/{pid}/timelapse").status_code == 409  # already rendered
    recent = client.get("/api/prints/recent").json()
    assert next(p for p in recent if p["id"] == pid)["timelapse"] == "ready"


def test_frame_runs_before_the_deretract(tmp_path):
    """No G92 after the layer change: the frame must come before the bare deretract, while still retracted."""
    src, dst = tmp_path / "a.gcode", tmp_path / "b.gcode"
    src.write_text(";LAYER_CHANGE\n;Z:0.4\n;HEIGHT:0.2\nG1 E-1 F2400\nG1 Z.4 F300\nG1 X20 Y20 F9000\n"
                   "G1 E.8 F2100\nG1 X30 Y20 E.5\n")
    assert timelapse.inject(src, dst) == 1
    out = dst.read_text().splitlines()
    assert out[out.index("TIMELAPSE_FRAME") + 1] == "G1 E.8 F2100"
    assert out.index("G1 E-1 F2400") < out.index("TIMELAPSE_FRAME")
