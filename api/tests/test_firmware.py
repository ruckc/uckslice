"""Firmware relay: uckprint's firmware images, downloaded through uckslice behind its login."""
from tests.conftest import FakeUckprint


def test_list_firmware(client, uckprint):
    [f] = client.get("/api/firmware").json()
    assert f["name"] == "ender5-skr-mini-e3-v3" and f["printer"] == "ender5" and f["sha256"] == "ab12"
    assert f["download_url"] == "/api/firmware/ender5-skr-mini-e3-v3/firmware.bin"  # uckslice's path, not uckprint's
    assert f["config_url"] == "/api/firmware/ender5-skr-mini-e3-v3/firmware.config"


def test_download_firmware(client, uckprint):
    r = client.get("/api/firmware/ender5-skr-mini-e3-v3/firmware.bin")
    assert r.status_code == 200 and r.content == FakeUckprint.FIRMWARE_BIN
    assert r.headers["content-disposition"] == 'attachment; filename="firmware.bin"'
    assert r.headers["x-sha256"] == "ab12" and r.headers["content-type"] == "application/octet-stream"
    assert uckprint.router.calls.last.request.headers["authorization"] == "Bearer upk_test"
    c = client.get("/api/firmware/ender5-skr-mini-e3-v3/firmware.config")
    assert c.status_code == 200 and "CONFIG_MACH_STM32" in c.text and "x-sha256" not in c.headers


def test_firmware_errors(client, uckprint):
    for bad in ("/api/firmware/nope/firmware.bin", "/api/firmware/ender5-skr-mini-e3-v3/info.json",
                "/api/firmware/..%2Fcameras/firmware.bin"):
        assert client.get(bad).status_code == 404, bad
