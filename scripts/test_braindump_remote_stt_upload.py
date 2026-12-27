#!/usr/bin/env python3
"""BrainDump remote STT upload tests.

A remote STT endpoint may be a whisper.cpp server (accepts webm/ogg) or an
OpenAI-compatible server such as parakeet.cpp / Fluid Speech Pro (WAV only).
The upload therefore has to be normalised before the request leaves the app.
"""

import json
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "api"))

from routers.braindump_v2 import (  # noqa: E402
    _is_wav_payload,
    _prepare_remote_stt_upload,
    _transcribe_remote_whisper,
)


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def _sine_wav_bytes(seconds: float = 0.4) -> bytes:
    sample_rate = 16000
    frames = int(sample_rate * seconds)
    samples = bytearray()
    for index in range(frames):
        value = int(0.2 * 32767 * __import__("math").sin(2 * __import__("math").pi * 440 * index / sample_rate))
        samples.extend(struct.pack("<h", value))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "tone.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(sample_rate)
            handle.writeframes(bytes(samples))
        return path.read_bytes()


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def test_wav_payload_is_detected():
    assert_true(_is_wav_payload(_sine_wav_bytes()), "synthetic WAV should be detected as WAV")
    assert_true(not _is_wav_payload(b"OggS" + b"\x00" * 40), "Ogg payload must not be detected as WAV")
    assert_true(not _is_wav_payload(b"RIFF"), "short payload must not be detected as WAV")


def test_wav_upload_is_forwarded_unchanged():
    audio = _sine_wav_bytes()
    with patch("routers.braindump_v2._convert_audio_to_wav") as convert:
        name, payload, content_type, conversion_ms = _prepare_remote_stt_upload(audio, "segment-1.webm", "audio/webm")
    assert_true(not convert.called, "already-WAV input must not be converted again")
    assert_true(payload is audio, "WAV payload must be forwarded untouched")
    assert_true(name == "segment-1.webm", "original filename must be preserved for WAV input")
    assert_true(conversion_ms == 0.0, "passthrough must report zero conversion time")


def test_non_wav_upload_is_converted_to_wav():
    converted_wav = _sine_wav_bytes()
    with patch("routers.braindump_v2._convert_audio_to_wav", side_effect=lambda source, target: (target.write_bytes(converted_wav), 17.5)[1]) as convert:
        name, payload, content_type, conversion_ms = _prepare_remote_stt_upload(b"OggS" + b"\x00" * 800, "segment-7.ogg", "audio/ogg")
    assert_true(convert.call_count == 1, "non-WAV upload must be converted once")
    source, target = convert.call_args.args
    assert_true(Path(source).suffix == ".ogg", f"conversion source should keep the original suffix: {source}")
    assert_true(Path(target).name == "segment.wav", f"conversion target should be a wav file: {target}")
    assert_true(name == "segment.wav", f"converted upload should be named segment.wav, got {name}")
    assert_true(content_type == "audio/wav", f"converted upload should be audio/wav, got {content_type}")
    assert_true(payload == converted_wav, "converted bytes must be uploaded")
    assert_true(conversion_ms == 17.5, f"conversion time must be propagated, got {conversion_ms}")


def test_real_conversion_produces_readable_wav():
    if not _ffmpeg_available():
        print("↷ ffmpeg not installed, skipping real conversion check")
        return
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "tone.wav"
        ogg_path = Path(tmp) / "tone.ogg"
        wav_path.write_bytes(_sine_wav_bytes())
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav_path), "-c:a", "libvorbis", str(ogg_path)],
            check=True,
            capture_output=True,
        )
        ogg_bytes = ogg_path.read_bytes()
        name, payload, content_type, conversion_ms = _prepare_remote_stt_upload(ogg_bytes, "segment-3.ogg", "audio/ogg")
        assert_true(name == "segment.wav" and content_type == "audio/wav", "converted upload metadata is wrong")
        assert_true(_is_wav_payload(payload), "converted payload must be a WAV file")
        assert_true(conversion_ms > 0, "real conversion must report elapsed time")
        with tempfile.TemporaryDirectory() as check_tmp:
            check_path = Path(check_tmp) / "check.wav"
            check_path.write_bytes(payload)
            with wave.open(str(check_path), "rb") as handle:
                assert_true(handle.getnchannels() == 1, "converted audio must be mono")
                assert_true(handle.getframerate() == 16000, "converted audio must be 16 kHz")


class _SttRecorder(BaseHTTPRequestHandler):
    captured: dict = {}

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("content-length", "0"))
        body = self.rfile.read(length)
        type(self).captured = {"body": body, "content_type": self.headers.get("content-type", "")}
        payload = json.dumps({"text": "  Milch   kaufen  "}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        return


def _run_against_local_stt(audio: bytes, filename: str, content_type: str):
    server = HTTPServer(("127.0.0.1", 0), _SttRecorder)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    try:
        config = {
            "stt_url": f"http://127.0.0.1:{server.server_port}/v1/audio/transcriptions",
            "stt_language": "de",
            "stt_timeout_seconds": 10,
        }
        result = _transcribe_remote_whisper(audio, filename, content_type, config)
    finally:
        thread.join(timeout=10)
        server.server_close()
    return result, _SttRecorder.captured


def test_remote_request_sends_wav_for_browser_recordings():
    audio = b"OggS" + b"\x00" * 800
    converted = _sine_wav_bytes()
    with patch("routers.braindump_v2._convert_audio_to_wav", side_effect=lambda source, target: (target.write_bytes(converted), 5.0)[1]):
        (conversion_ms, stt_ms, transcript), captured = _run_against_local_stt(audio, "segment-2.webm", "audio/webm")
    assert_true(conversion_ms == 5.0 and stt_ms > 0, "timings must separate conversion from the request")
    assert_true(transcript == "Milch kaufen", f"transcript should be normalised, got {transcript!r}")
    assert_true("filename=\"segment.wav\"" in captured["body"].decode("latin-1"), "uploaded filename should be segment.wav")
    assert_true("Content-Type: audio/wav" in captured["body"].decode("latin-1"), "uploaded part should be audio/wav")
    assert_true(b"RIFF" in captured["body"], "uploaded body must carry WAV data")
    assert_true("language" in captured["body"].decode("latin-1"), "configured language should still be forwarded")


def test_remote_request_keeps_wav_untouched():
    audio = _sine_wav_bytes()
    (conversion_ms, stt_ms, transcript), captured = _run_against_local_stt(audio, "segment-9.wav", "audio/wav")
    assert_true(conversion_ms == 0.0 and stt_ms > 0, "WAV upload must not report conversion time")
    assert_true(transcript == "Milch kaufen", "transcript from a JSON STT response must be returned")
    assert_true(audio in captured["body"], "original WAV bytes must reach the server unchanged")


def main():
    tests = [
        test_wav_payload_is_detected,
        test_wav_upload_is_forwarded_unchanged,
        test_non_wav_upload_is_converted_to_wav,
        test_real_conversion_produces_readable_wav,
        test_remote_request_sends_wav_for_browser_recordings,
        test_remote_request_keeps_wav_untouched,
    ]
    for test in tests:
        test()
        print(f"✅ {test.__name__}")
    print(f"\nBrainDump remote STT upload tests passed: {len(tests)}/{len(tests)}")


if __name__ == "__main__":
    main()
