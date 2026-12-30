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
import re
import secrets
import sys
import threading
import time
import warnings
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


# ---------- cloned (custom) voices ----------

VOICES_DIR = Path(
    os.environ.get("NEUTTS_VOICES_DIR")
    or (
        Path(os.environ["XDG_DATA_HOME"]) / "neutts" / "voices"
        if os.environ.get("XDG_DATA_HOME")
        else Path.home() / ".local" / "share" / "neutts" / "voices"
    )
)
REGISTRY = VOICES_DIR / "voices.json"
MAX_VOICE_BODY = 32 * 1024 * 1024
MAX_VOICE_AUDIO = 20 * 1024 * 1024
MAX_SAMPLE_SECONDS = 30.0

# Warnings add_voice may raise, matched by phrase, in the words a user reads.
VOICE_WARNING_HINTS = [
    ("under 3 seconds", "参考音频不足 3 秒，克隆相似度会降低；5–8 秒效果最好。"),
    ("A long recording", "参考音频偏长，会拖慢合成速度；5–8 秒足够。"),
    ("sound just before the first word", "录音开头或结尾可能有杂音，裁掉后克隆效果更好。"),
    ("word timings may be off", "这个音色生成的逐词时间可能略有偏差。"),
    ("transcript doesn't seem to match", "参考文本与录音似乎不一致：请确认逐字对应，且只包含录音里说出的词。"),
    ("noisy", "录音有噪音，克隆出的音色也会带噪音；在更安静的环境录制效果更好。"),
    ("lot of echo", "录音回声较重，靠近麦克风录制效果更好。"),
]

# Values add_voice may raise, matched by phrase, in the words a user reads.
VOICE_ERROR_HINTS = [
    ("transcript has no words", "请填写参考音频里说出的文字（参考文本）。"),
    ("no audio", "参考音频没有声音，请换一段有人说话的录音。"),
    ("silent", "参考音频没有声音，请换一段有人说话的录音。"),
    ("over a minute", "参考音频太长，请使用 5–8 秒、最多 20 秒的录音。"),
    ("pause of over 2", "录音中有超过 2 秒的停顿，剪掉停顿后再试。"),
    ("seems to last over 2", "请检查参考文本是否包含录音里说出的每个词，并剪掉首尾杂音或过长停顿。"),
    ("too many words", "参考文本比录音里说的词多，只填录音里出现的词。"),
    ("transcript is too long", "参考文本比录音里说的词多，只填录音里出现的词。"),
    ("s of speech", "录音里的话太多，请剪到 5–8 秒（最多 20 秒）再试。"),
    ("samples", "无法读取这个音频文件，请使用 WAV、MP3、FLAC 或 OGG 格式。"),
]
_LOOKS_LIKE = re.compile(r"it looks (\w+), but")
_EN_LANGUAGE = {
    "English": "en",
    "French": "fr",
    "German": "de",
    "Spanish": "es",
    "Portuguese": "pt",
    "Italian": "it",
    "Chinese": "zh",
    "Japanese": "ja",
    "Korean": "ko",
}


def voice_warning_hint(message):
    for phrase, hint in VOICE_WARNING_HINTS:
        if phrase in message:
            return hint
    return str(message)


def voice_error_hint(message):
    found = _LOOKS_LIKE.search(str(message))
    if found:
        code = _EN_LANGUAGE.get(found.group(1))
        name = LANGUAGE_NAMES.get(code, found.group(1))
        return f"录音听起来像{name}，和所选的录音语言不一致；请把“录音语言”改成{name}，或换一段对应语言的录音。"
    for phrase, hint in VOICE_ERROR_HINTS:
        if phrase in str(message):
            return hint
    return "这段录音不能用来克隆音色，请换一段清晰、单人、5–8 秒的录音再试（" + str(message) + "）"


def load_registry():
    if not REGISTRY.is_file():
        return []
    try:
        data = json.loads(REGISTRY.read_text("utf-8"))
    except (OSError, ValueError):
        sys.stderr.write("[engine] custom voices registry unreadable, ignored\n")
        return []
    items = data.get("voices") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [
        item
        for item in items
        if isinstance(item, dict)
        and all(isinstance(item.get(key), str) and item.get(key) for key in ("id", "label", "language", "transcript"))
    ]


def save_registry(items):
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_name(REGISTRY.name + ".tmp")
    tmp.write_text(json.dumps({"voices": items}, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, REGISTRY)


def load_custom_voices(supported):
    """Reopen saved voice files (.mtv) as speakers after the model is loaded."""
    loaded = 0
    for item in load_registry():
        voice_id = item["id"]
        if item["language"] not in supported:
            sys.stderr.write(f"[engine] custom voice {voice_id}: unsupported language {item['language']}\n")
            continue
        path = VOICES_DIR / f"{voice_id}.mtv"
        if not path.is_file():
            sys.stderr.write(f"[engine] custom voice {voice_id}: missing {path.name}\n")
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                TTS.add_voice(voice_id, str(path), item["transcript"], item["language"])
        except Exception as error:  # noqa: BLE001
            sys.stderr.write(f"[engine] custom voice {voice_id} not loaded: {error}\n")
            continue
        VOICES.append(
            {
                "id": voice_id,
                "language": item["language"],
                "label": item["label"],
                "custom": True,
            }
        )
        loaded += 1
    return loaded


def create_voice(body):
    name = str(body.get("name") or "").strip()
    transcript = str(body.get("transcript") or "").strip()
    language = base_language(body.get("language") or "")
    encoded = body.get("audio") or ""

    if not name:
        return 400, {"error": "请给音色起个名字"}
    if len(name) > 32:
        return 400, {"error": "音色名称过长（最多 32 个字）"}
    if not transcript:
        return 400, {"error": "请填写参考音频里说出的文字（参考文本）"}
    if len(transcript) > 600:
        return 400, {"error": "参考文本过长，请控制在 600 字以内"}
    supported = {item["code"] for item in LANGUAGES}
    if language not in supported:
        return 400, {"error": f"不支持的语言：{language or '（空）'}"}
    if not isinstance(encoded, str) or not encoded.strip():
        return 400, {"error": "请选择参考音频文件"}
    try:
        raw = base64.b64decode("".join(encoded.split()), validate=True)
    except (ValueError, TypeError):
        return 400, {"error": "音频数据格式无效"}
    if not raw:
        return 400, {"error": "参考音频是空文件"}
    if len(raw) > MAX_VOICE_AUDIO:
        return 413, {"error": "参考音频文件过大（最多 20 MB）"}

    try:
        import soundfile

        samples, rate = soundfile.read(io.BytesIO(raw), dtype="float32", always_2d=True)
    except Exception:  # noqa: BLE001
        return 400, {"error": "无法读取这个音频文件，请使用 WAV、MP3、FLAC 或 OGG 格式"}
    if samples.size == 0 or rate <= 0:
        return 400, {"error": "无法读取这个音频文件，请使用 WAV、MP3、FLAC 或 OGG 格式"}
    seconds = len(samples) / float(rate)
    if seconds > MAX_SAMPLE_SECONDS:
        return 400, {"error": f"参考音频 {seconds:.0f} 秒太长，请剪到 5–8 秒（最多 20 秒）再试"}
    if seconds < 0.5:
        return 400, {"error": "参考音频太短，请使用 5–8 秒的清晰人声"}

    voice_id = "custom-" + secrets.token_hex(4)
    mtv_path = VOICES_DIR / f"{voice_id}.mtv"
    try:
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return 500, {"error": f"无法创建音色目录：{error}"}

    hints = []
    with LOCK:
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                TTS.add_voice(voice_id, (samples, int(rate)), transcript, language=language, save_as=str(mtv_path))
            seen = set()
            for item in caught:
                hint = voice_warning_hint(str(item.message))
                if hint not in seen:
                    seen.add(hint)
                    hints.append(hint)
        except ValueError as error:
            try:
                mtv_path.unlink()
            except OSError:
                pass
            return 400, {"error": voice_error_hint(str(error))}
        except Exception as error:  # noqa: BLE001
            sys.stderr.write(f"[engine] add_voice failed: {error!r}\n")
            try:
                mtv_path.unlink()
            except OSError:
                pass
            return 500, {"error": f"克隆音色失败：{error}"}
        if not mtv_path.is_file():
            return 500, {"error": "克隆音色失败：未生成音色文件"}

        registry = load_registry()
        registry.append(
            {
                "id": voice_id,
                "label": name,
                "language": language,
                "transcript": transcript,
                "created": int(time.time()),
            }
        )
        try:
            save_registry(registry)
        except OSError as error:
            try:
                TTS.remove_voice(voice_id)
            except Exception:  # noqa: BLE001
                pass
            try:
                mtv_path.unlink()
            except OSError:
                pass
            return 500, {"error": f"保存音色失败：{error}"}
        entry = {"id": voice_id, "language": language, "label": name, "custom": True}
        VOICES.append(entry)

    return 200, {"voice": entry, "warnings": hints}


def delete_voice(voice_id):
    entry = next((v for v in VOICES if v["id"] == voice_id), None)
    if entry is None:
        return 404, {"error": "音色不存在"}
    if not entry.get("custom"):
        return 400, {"error": "内置音色不能删除"}
    registry = load_registry()
    remaining = [item for item in registry if item.get("id") != voice_id]
    with LOCK:
        try:
            TTS.remove_voice(voice_id)
        except Exception:  # noqa: BLE001
            pass
        try:
            (VOICES_DIR / f"{voice_id}.mtv").unlink()
        except OSError:
            pass
        if len(remaining) != len(registry):
            try:
                save_registry(remaining)
            except OSError as error:
                return 500, {"error": f"保存音色列表失败：{error}"}
        VOICES.remove(entry)
    return 200, {"ok": True, "id": voice_id}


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

    def _read_json_body(self, limit):
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > limit:
            self._send_error_json(400, "请求体大小无效")
            return None
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_error_json(400, "请求体不是有效的 JSON")
            return None
        if not isinstance(body, dict):
            self._send_error_json(400, "请求体格式不正确")
            return None
        return body

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if not self._authorized():
            return self._send_error_json(403, "forbidden")
        if path == "/api/voices":
            body = self._read_json_body(MAX_VOICE_BODY)
            if body is None:
                return
            status, payload = create_voice(body)
            return self._send_json(status, payload)
        if path != "/api/synthesize":
            return self._send_error_json(404, "not found")
        body = self._read_json_body(1_000_000)
        if body is None:
            return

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
        if base_language(entry["language"]) != language and not entry.get("custom"):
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


    def do_DELETE(self):
        path = self.path.split("?", 1)[0]
        if not self._authorized():
            return self._send_error_json(403, "forbidden")
        if not path.startswith("/api/voices/"):
            return self._send_error_json(404, "not found")
        voice_id = path[len("/api/voices/"):]
        status, payload = delete_voice(voice_id)
        return self._send_json(status, payload)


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
    custom = load_custom_voices(supported)
    if custom:
        print(f"Loaded {custom} custom voice(s) from {VOICES_DIR}", flush=True)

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
