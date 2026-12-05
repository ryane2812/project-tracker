"""Speech to text through a local OpenAI-compatible server (for example Speaches / faster-whisper)."""

import requests

from . import service

MAX_AUDIO_BYTES = 10 * 1024 * 1024


class SttError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def transcribe(db, data, content_type):
    settings = service.get_settings(db)
    base = (settings.get("stt_url") or "").rstrip("/")
    if not base:
        raise SttError("Set the speech-to-text address in Settings first.")
    if not data:
        raise service.Invalid("No audio was received")
    if len(data) > MAX_AUDIO_BYTES:
        raise service.Invalid("That recording is too long (maximum about 10 MB)")
    kind = (content_type or "").split(";")[0].strip().lower()
    if not (kind.startswith("audio/") or kind in ("video/webm", "video/mp4")):
        raise service.Invalid("That is not an audio recording")
    model = settings.get("stt_model") or "Systran/faster-whisper-small"
    name = "speech.mp4" if "mp4" in kind else "speech.ogg" if "ogg" in kind else "speech.wav" if "wav" in kind else "speech.webm"
    try:
        resp = requests.post(
            base + "/v1/audio/transcriptions",
            files={"file": (name, data, kind)},
            data={"model": model, "response_format": "json"},
            timeout=120,
        )
    except requests.RequestException as exc:
        raise SttError(f"Could not reach the speech-to-text server at {settings['stt_url']} ({type(exc).__name__}). Check it is running and the address in Settings.")
    if resp.status_code == 404:
        raise SttError(
            f'The speech server does not have the model "{model}" installed. With Speaches, install it once with: '
            f'curl -X POST {base}/v1/models/{model}'
        )
    if resp.status_code >= 400:
        raise SttError(f"The speech-to-text server returned an error (HTTP {resp.status_code}).")
    try:
        return (resp.json().get("text") or "").strip()
    except ValueError:
        raise SttError("The speech-to-text server sent a reply the app could not read")
