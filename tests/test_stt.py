import pytest

from app import stt
from conftest import make


class Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d


AUDIO = b"\x1aE\xdf\xa3" + b"0" * 3000


def post(ui, data=AUDIO, ctype="audio/webm;codecs=opus"):
    return ui.post("/ui/stt", data=data, headers={"Content-Type": ctype, "X-Requested-With": "tracker"})


def test_needs_a_configured_server(ui):
    r = post(ui)
    assert r.status_code == 502 and "Settings" in r.get_json()["message"]


def test_audio_goes_to_the_local_server_and_text_comes_back(ui, monkeypatch):
    ui.open_ui("PUT", "/settings", json={"stt_url": "http://whisper.lan:8000/", "stt_model": "Systran/faster-whisper-small.en"})
    seen = {}

    def fake(url, files=None, data=None, timeout=None):
        seen.update(url=url, files=files, data=data)
        return Resp({"text": " add a permits step "})

    monkeypatch.setattr(stt.requests, "post", fake)
    r = post(ui)
    assert r.get_json() == {"text": "add a permits step"}
    assert seen["url"] == "http://whisper.lan:8000/v1/audio/transcriptions"
    assert seen["data"]["model"] == "Systran/faster-whisper-small.en" and seen["files"]["file"][0] == "speech.webm"


def test_missing_model_gives_the_install_command(ui, monkeypatch):
    ui.open_ui("PUT", "/settings", json={"stt_url": "http://whisper.lan:8000"})
    monkeypatch.setattr(stt.requests, "post", lambda *a, **k: Resp({}, 404))
    msg = post(ui).get_json()["message"]
    assert "curl -X POST http://whisper.lan:8000/v1/models/Systran/faster-whisper-small" in msg


def test_rejects_non_audio_and_requires_the_header(ui):
    ui.open_ui("PUT", "/settings", json={"stt_url": "http://whisper.lan:8000"})
    assert post(ui, ctype="text/plain").status_code == 422
    assert ui.post("/ui/stt", data=AUDIO, headers={"Content-Type": "audio/webm"}).status_code == 403
