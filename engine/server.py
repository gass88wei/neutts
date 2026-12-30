#!/usr/bin/env python3
"""Local HTTP engine for the NeuTTS desktop app.

Serves /api/health, /api/voices and /api/synthesize on 127.0.0.1, using the
official `neutts` package with local model files. Requires X-Neutts-Token on
every request (set by the Go shell)."""
import argparse
import base64
import io
import json
import os
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import metadata
from pathlib import Path

os.environ["NEUTTS_TELEMETRY"] = "0"
os.environ["DO_NOT_TRACK"] = "1"

import numpy as np  # noqa: E402
import neutts  # noqa: E402
from neutts import NeuTTSMini  # noqa: E402
from textsplit import split_text  # noqa: E402

SAMPLE_RATE = 24000
MAX_TEXT = 2000
LANGUAGE_NAMES = {
    "zh": "中文",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "pt": "葡萄牙语",
    "it": "意大利语",
}
LANGUAGE_ORDER = ["zh", "en", "ja", "ko", "fr", "de", "es", "pt", "it"]

_VOICES = json.loads(
    (Path(neutts.__file__).parent / "voices" / "voices.json").read_text("utf-8")
)
LOCK = threading.Lock()
TTS = None
LANGUAGES = []
VOICES = []


def to_wav(audio):
    """Encode float32 mono samples (24 kHz) as a 16-bit PCM WAV."""
    pcm = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def synthesize(text, voice, language):
    """Return (audio, words); words carry start/end seconds, shifted per split piece."""
    pieces = split_text(text, language)
    if not pieces:
        raise ValueError("没有可朗读的文字")
    chunks = []
    words = []
    offset = 0.0
    with LOCK:
        for piece in pieces:
            audio, parts = TTS.infer_with_words(piece, speaker=voice, language=language)
            arr = np.asarray(audio, dtype=np.float32)
            for word in parts:
                if not getattr(word, "spoken", True):
                    continue
                words.append(
                    {
                        "text": word.text,
                        "start": round(offset + float(word.start), 2),
                        "end": round(offset + float(word.end), 2),
                    }
                )
            offset += len(arr) / SAMPLE_RATE
            chunks.append(arr)
    audio = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)
    return audio, words


def base_language(tag):
    return str(tag or "").split("-")[0].split("_")[0].strip().lower()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "neutts-engine"

    def log_message(self, fmt, *args):
        sys.stderr.write("[engine] " + (fmt % args) + "\n")

    def _authorized(self):
        token = os.environ.get("NEUTTS_TOKEN", "")
        if not token:
            return True
        return self.headers.get("X-Neutts-Token", "") == token

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status, message):
        self._send_json(status, {"error": message})

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not self._authorized():
            return self._send_error_json(403, "forbidden")
        if path == "/api/health":
            return self._send_json(
                200,
                {"ok": True, "sample_rate": SAMPLE_RATE, "version": VERSION},
            )
        if path == "/api/voices":
            return self._send_json(200, {"voices": VOICES, "languages": LANGUAGES})
        return self._send_error_json(404, "not found")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if not self._authorized():
            return self._send_error_json(403, "forbidden")
        if path != "/api/synthesize":
            return self._send_error_json(404, "not found")
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            return self._send_error_json(400, "请求体大小无效")
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._send_error_json(400, "请求体不是有效的 JSON")
        if not isinstance(body, dict):
            return self._send_error_json(400, "请求体格式不正确")

        text = str(body.get("text") or "").strip()
        voice = str(body.get("voice") or "").strip()
        language = base_language(body.get("language") or "zh")

        if not text:
            return self._send_error_json(400, "请输入要朗读的文字")
        if len(text) > MAX_TEXT:
            return self._send_error_json(400, f"文本过长（上限 {MAX_TEXT} 字符）")
        supported = {item["code"] for item in LANGUAGES}
        if language not in supported:
            return self._send_error_json(400, f"不支持的语言：{language}")
        entry = next((v for v in VOICES if v["id"] == voice), None)
        if entry is None:
            return self._send_error_json(400, f"未知音色：{voice}")
        if base_language(entry["language"]) != language:
            return self._send_error_json(
                400,
                f"音色 {voice} 的语言是 {entry['language']}，与所选语言 {language} 不一致",
            )

        try:
            audio, words = synthesize(text, voice, language)
        except ValueError as error:
            return self._send_error_json(400, str(error))
        except Exception as error:  # noqa: BLE001
            sys.stderr.write(f"[engine] synthesis failed: {error!r}\n")
            return self._send_error_json(500, f"合成失败：{error}")

        wav = to_wav(audio)
        self._send_json(
            200,
            {
                "sample_rate": SAMPLE_RATE,
                "duration": round(len(audio) / SAMPLE_RATE, 2),
                "audio": base64.b64encode(wav).decode("ascii"),
                "words": words,
            },
        )


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _detect_version():
    for package in ("neutts",):
        try:
            return metadata.version(package)
        except metadata.PackageNotFoundError:
            continue
    return "unknown"


VERSION = _detect_version()


def main():
    global TTS, LANGUAGES, VOICES
    parser = argparse.ArgumentParser(description="NeuTTS local engine")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--models", required=True)
    args = parser.parse_args()

    models = Path(args.models).resolve()
    if not models.is_dir():
        sys.exit(f"模型目录不存在: {models}")

    has_ja = (models / "japanese" / "sys.dic").is_file()
    LANGUAGES = [
        {"code": code, "name": LANGUAGE_NAMES[code]}
        for code in LANGUAGE_ORDER
        if code != "ja" or has_ja
    ]
    supported = {item["code"] for item in LANGUAGES}
    speakers = set(NeuTTSMini.SPEAKERS)
    VOICES = [
        {
            "id": name,
            "language": info["language"],
            "label": name,
        }
        for name, info in _VOICES.items()
        if name in speakers
        and base_language(info["language"]) in supported
    ]
    if not VOICES:
        sys.exit("没有可用音色：模型数据似乎不完整")

    print(f"Loading NeuTTS Mini 1 from {models} ...", flush=True)
    default_language = "zh" if "zh" in supported else "en"
    TTS = NeuTTSMini(
        backbone_repo=str(models),
        language=default_language,
        watermark=False,
        telemetry=False,
    )

    server = Server((args.host, args.port), Handler)
    print(
        "NEUTTS_ENGINE_READY " + json.dumps({"port": server.server_address[1]}),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        try:
            TTS.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    main()
