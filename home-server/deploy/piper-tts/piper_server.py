#!/usr/bin/env python3
"""Small local Piper TTS service for DeepTutor.

Exposes an OpenAI-compatible POST /v1/audio/speech endpoint. Text is split
into sentences and synthesized one sentence at a time, then joined into a
single WAV with a short pause between sentences. The model stays resident for
the lifetime of the process.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from piper import PiperVoice
from piper.config import SynthesisConfig

MODEL_PATH = Path(os.environ.get("PIPER_MODEL", "/models/en_GB-alba-medium.onnx"))
VOICE_NAME = os.environ.get("PIPER_VOICE", MODEL_PATH.stem)
ZH_VOICE_NAME = os.environ.get("PIPER_ZH_VOICE", "zh-CN-XiaoxiaoNeural")
API_KEY = os.environ.get("PIPER_API_KEY", "").strip()
MAX_CHARS = int(os.environ.get("PIPER_MAX_CHARS", "4096"))
HOST = os.environ.get("PIPER_HOST", "0.0.0.0")
PORT = int(os.environ.get("PIPER_PORT", "5002"))
SENTENCE_PAUSE_SECONDS = float(os.environ.get("PIPER_SENTENCE_PAUSE", "0.12"))
CJK_RE = re.compile(r"[㐀-鿿]")
LATIN_RE = re.compile(r"[A-Za-z]")
SAMPLE_RATE = 22050

print(f"loading Piper model {MODEL_PATH} as {VOICE_NAME}", flush=True)
started = time.perf_counter()
VOICE = PiperVoice.load(str(MODEL_PATH))
print(f"Piper model loaded in {time.perf_counter() - started:.2f}s", flush=True)
SYNTH_LOCK = threading.Lock()


def split_sentences(text: str) -> list[str]:
    """Split English/Chinese prose at sentence-ending punctuation."""
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return []
    parts = re.split(r"(?<=[.!?。！？])\s*", compact)
    return [part.strip() for part in parts if part.strip()]


def edge_rate(speed: float) -> str:
    if not 0.5 <= speed <= 2.0:
        raise ValueError("speed must be between 0.5 and 2.0")
    return f"{round((speed - 1) * 100):+d}%"


def split_language_runs(text: str) -> list[tuple[str, str]]:
    """Split text into Chinese and English runs while preserving order."""
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return []
    pieces = re.findall(r"[㐀-鿿]+|[^㐀-鿿]+", compact)
    runs: list[list[str]] = []
    prefix = ""
    for piece in pieces:
        if CJK_RE.search(piece):
            lang = "zh"
        elif LATIN_RE.search(piece):
            lang = "en"
        else:
            # Punctuation, digits and whitespace stay with the preceding
            # language; leading neutral text is prepended to the first run.
            if runs:
                runs[-1][1] += piece
            else:
                prefix += piece
            continue
        value = piece.strip()
        if not value:
            continue
        if not runs:
            value = (prefix + value).strip()
            prefix = ""
        if runs and runs[-1][0] == lang:
            runs[-1][1] += " " + value
        else:
            runs.append([lang, value])
    if prefix:
        if runs:
            runs[0][1] = prefix.strip() + " " + runs[0][1]
        else:
            return []
    return [(lang, value.strip()) for lang, value in runs if value.strip()]


def synth_local_pcm(text: str, speed: float) -> tuple[bytes, int]:
    config = SynthesisConfig(length_scale=1.0 / speed, normalize_audio=True)
    pcm = bytearray()
    sample_rate = SAMPLE_RATE
    with SYNTH_LOCK:
        for sentence in split_sentences(text):
            for chunk in VOICE.synthesize(sentence, syn_config=config):
                sample_rate = chunk.sample_rate
                pcm.extend(chunk.audio_int16_bytes)
    return bytes(pcm), sample_rate


def synth_edge_pcm(text: str, speed: float) -> bytes:
    """Use Microsoft Edge Xiaoxiao for a Chinese run, decoded to local PCM."""
    import edge_tts

    async def collect() -> bytes:
        communicate = edge_tts.Communicate(text, ZH_VOICE_NAME, rate=edge_rate(speed))
        audio = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                data = chunk.get("data") or b""
                if data:
                    audio.extend(data)
        return bytes(audio)

    mp3 = asyncio.run(asyncio.wait_for(collect(), timeout=20))
    if not mp3:
        raise RuntimeError("Edge TTS returned no audio")
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", "pipe:0", "-ar", str(SAMPLE_RATE), "-ac", "1",
            "-f", "s16le", "pipe:1",
        ],
        input=mp3,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=20,
    )
    return result.stdout


def synthesize_wav(text: str, speed: float) -> tuple[bytes, int]:
    if not 0.5 <= speed <= 2.0:
        raise ValueError("speed must be between 0.5 and 2.0")
    runs = split_language_runs(text)
    if not runs:
        raise ValueError("no speakable text")
    pcm = bytearray()
    silence = b"\x00\x00" * int(SAMPLE_RATE * SENTENCE_PAUSE_SECONDS)
    for lang, part in runs:
        if lang == "en":
            part_pcm, part_rate = synth_local_pcm(part, speed)
            if part_rate != SAMPLE_RATE:
                import audioop
                part_pcm = audioop.ratecv(part_pcm, 2, 1, part_rate, SAMPLE_RATE, None)[0]
        else:
            part_pcm = synth_edge_pcm(part, speed)
        pcm.extend(part_pcm)
        pcm.extend(silence)
    if pcm.endswith(silence):
        del pcm[-len(silence):]
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(bytes(pcm))
    return output.getvalue(), len(runs)


def wav_to_mp3(wav_bytes: bytes) -> bytes:
    """Encode the concatenated WAV once; browsers handle MP3 streams reliably."""
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "wav", "-i", "pipe:0",
            "-codec:a", "libmp3lame", "-b:a", "64k",
            "-f", "mp3", "pipe:1",
        ],
        input=wav_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
        timeout=15,
    )
    return result.stdout


class Handler(BaseHTTPRequestHandler):
    server_version = "PiperTTS/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self) -> bool:
        if not API_KEY:
            return True
        header = self.headers.get("Authorization", "")
        return header == f"Bearer {API_KEY}"

    def do_GET(self) -> None:
        if self.path in {"/health", "/health/"}:
            self.send_json(200, {
                "status": "ok",
                "voice": VOICE_NAME,
                "zh_voice": ZH_VOICE_NAME,
                "model": MODEL_PATH.name,
                "sample_rate": 22050,
                "segmented": True,
            })
            return
        if self.path in {"/v1/models", "/v1/models/"}:
            self.send_json(200, {"data": [{"id": "piper", "object": "model"}]})
            return
        self.send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path not in {"/v1/audio/speech", "/v1/audio/speech/"}:
            self.send_json(404, {"error": "not found"})
            return
        if not self.authorized():
            self.send_json(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                raise ValueError("invalid request size")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            text = str(payload.get("input") or "").strip()
            if not text:
                raise ValueError("input is required")
            if len(text) > MAX_CHARS:
                raise ValueError(f"input exceeds {MAX_CHARS} characters")
            voice = str(payload.get("voice") or VOICE_NAME)
            if voice != VOICE_NAME:
                raise ValueError(f"unsupported voice: {voice}")
            response_format = str(payload.get("response_format") or "mp3").lower()
            if response_format not in {"mp3", "wav"}:
                raise ValueError("only mp3/wav responses are supported")
            speed = float(payload.get("speed") or 1.0)
            started_at = time.perf_counter()
            audio, sentence_count = synthesize_wav(text, speed)
            content_type = "audio/wav"
            if response_format == "mp3":
                audio = wav_to_mp3(audio)
                content_type = "audio/mpeg"
            elapsed_ms = round((time.perf_counter() - started_at) * 1000)
            print(f"synth chars={len(text)} sentences={sentence_count} speed={speed} fmt={response_format} ms={elapsed_ms} bytes={len(audio)}", flush=True)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc)})
            return
        except Exception as exc:
            print(f"synth failed: {type(exc).__name__}", flush=True)
            self.send_json(500, {"error": "speech synthesis failed"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Piper-Sentences", str(sentence_count))
        self.send_header("X-Piper-Ms", str(elapsed_ms))
        self.end_headers()
        self.wfile.write(audio)


def main() -> None:
    started_at = time.perf_counter()
    synthesize_wav("Good morning.", 1.0)
    print(f"Piper warmup done in {time.perf_counter() - started_at:.2f}s", flush=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Piper TTS listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
