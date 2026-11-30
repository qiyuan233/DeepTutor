"""Voice endpoints — text-to-speech and speech-to-text.

These are thin HTTP surfaces over :mod:`deeptutor.services.voice`. Config comes
from the admin-managed model catalog (``services.tts`` / ``services.stt``), so
voice is shared infrastructure like embedding/search — any authenticated user
may call it; it is not gated by per-user LLM grants.
"""

from __future__ import annotations

import logging
import secrets
import time

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from deeptutor.services.voice import (
    VoiceProviderError,
    stream_speech,
    synthesize_speech,
    transcribe_audio,
)
from deeptutor.services.voice.audio import _parse_pcm_content_type, _pcm16_to_wav
from deeptutor.services.voice.base import VoiceProviderTimeout

logger = logging.getLogger(__name__)

router = APIRouter()

# Guard against pathological uploads (the providers cap well below this anyway).
_MAX_AUDIO_BYTES = 25 * 1024 * 1024  # 25 MB, matching OpenAI's limit.

# A stream token only carries the text until the audio element requests it.
# Tokens are short lived and bounded so a page that is closed between the
# prepare call and the media request cannot leak memory.
_TTS_STREAM_TTL_SECONDS = 120.0
_TTS_STREAM_MAX_ENTRIES = 128
_tts_streams: dict[str, tuple[float, "TTSRequest"]] = {}


class TTSRequest(BaseModel):
    """Text-to-speech request body."""

    text: str = Field(..., min_length=1)
    voice: str | None = None
    format: str | None = None


@router.post("/tts")
async def text_to_speech(payload: TTSRequest) -> Response:
    """Synthesize ``text`` to audio using the active TTS provider."""
    try:
        audio, content_type = await synthesize_speech(
            payload.text,
            voice=payload.voice,
            response_format=payload.format,
        )
    except ValueError as exc:  # missing/invalid configuration
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except VoiceProviderTimeout as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except VoiceProviderError as exc:
        logger.warning("TTS provider error: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    pcm_info = _parse_pcm_content_type(content_type)
    if pcm_info:
        sample_rate, channels = pcm_info
        audio = _pcm16_to_wav(audio, sample_rate=sample_rate, channels=channels)
        content_type = "audio/wav"
    return Response(
        content=audio,
        media_type=content_type,
        headers={"Cache-Control": "no-store"},
    )


class TTSStreamPrepareResponse(BaseModel):
    """Short-lived token used by the browser's streaming audio element."""

    token: str
    expires_in: int


def _prune_tts_streams(now: float) -> None:
    for token, (expires_at, _) in list(_tts_streams.items()):
        if expires_at <= now:
            _tts_streams.pop(token, None)
    while len(_tts_streams) > _TTS_STREAM_MAX_ENTRIES:
        _tts_streams.pop(next(iter(_tts_streams)))


@router.post("/tts/stream", response_model=TTSStreamPrepareResponse)
async def prepare_tts_stream(payload: TTSRequest) -> TTSStreamPrepareResponse:
    """Prepare a progressive TTS stream; audio is fetched by an ``<audio>`` tag."""
    now = time.monotonic()
    _prune_tts_streams(now)
    token = secrets.token_urlsafe(24)
    _tts_streams[token] = (now + _TTS_STREAM_TTL_SECONDS, payload)
    return TTSStreamPrepareResponse(
        token=token, expires_in=int(_TTS_STREAM_TTL_SECONDS)
    )


@router.get("/tts/stream/{token}")
async def stream_tts(token: str) -> StreamingResponse:
    """Stream audio bytes as the provider synthesizes them.

    ``stream_speech`` awaits the first chunk before returning, so provider
    failures still produce a normal 4xx/5xx response instead of a broken media
    element. Subsequent chunks are flushed as they arrive.
    """
    entry = _tts_streams.get(token)
    if entry is None or entry[0] <= time.monotonic():
        _tts_streams.pop(token, None)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Speech stream expired."
        )
    payload = entry[1]
    try:
        iterator, content_type = await stream_speech(
            payload.text,
            voice=payload.voice,
            response_format=payload.format,
        )
    except ValueError as exc:  # missing/invalid configuration
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except VoiceProviderTimeout as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)) from exc
    except VoiceProviderError as exc:
        logger.warning("TTS stream provider error: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return StreamingResponse(
        iterator,
        media_type=content_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": "inline",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/debug/kb-index-pins")
async def kb_index_pins() -> dict:
    """Diagnostic snapshot of indexes pinned by open chat sockets."""
    from deeptutor.services.rag.pipelines.llamaindex import storage

    return storage.pinned_index_info()


@router.post("/stt")
async def speech_to_text(
    file: UploadFile = File(...),
    language: str | None = Form(default=None),
) -> dict[str, str]:
    """Transcribe an uploaded audio clip using the active STT provider."""
    audio = await file.read()
    if not audio:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty audio upload.")
    if len(audio) > _MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Audio exceeds the 25 MB limit.",
        )
    try:
        text = await transcribe_audio(
            audio,
            filename=file.filename or "audio.webm",
            content_type=file.content_type or "application/octet-stream",
            language=language,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except VoiceProviderError as exc:
        logger.warning("STT provider error: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return {"text": text}
