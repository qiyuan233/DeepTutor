# 2026-12-03 — Language-aware read-aloud and selection toolbar

This document describes the changes added to the `home-server/2026-11-30`
branch. It is written for a technical audience and contains no credentials,
personal data, or deployment secrets.

## Summary

- Read-aloud now splits a reply into short language runs and plays them in the
  original order.
- English is synthesized locally by Piper `en_GB-alba-medium`.
- Chinese is synthesized by Microsoft Edge `zh-CN-XiaoxiaoNeural` and is
  decoded/concatenated by the local TTS sidecar.
- The text-selection toolbar has a new left-to-right order: **Ask Dito**,
  language/partner picker, **Add to chat**, then **Play selection**.
- The old English-only filtering is removed. Mixed Chinese/English text is
  preserved; the sidecar routes each language run and the frontend prefetches
  the next run.

## Frontend changes

### `web/components/voice/SpeechButton.tsx`

- Splits text by sentence and then by language run:
  - English runs: up to 120 characters per request.
  - Chinese runs: up to 60 characters per request.
  - Total speech is capped at 4,000 characters, matching the previous
    read-aloud limit.
- Sends one language run per TTS request, so an English run does not wait for
  a separate Chinese request inside the same paragraph.
- Prefetches the next run while the current run is playing.
- Uses one unlocked audio element and blob URLs; playback rate, auto-play,
  stop/cleanup, and selection read-aloud remain supported.
- On stop, aborts in-flight fetch requests, revokes object URLs, and clears the
  media source so the backend can cancel synthesis.

### `web/features/chat/components/SelectionActions.tsx`

- Orders the selection actions from left to right:
  1. Ask Dito
  2. Ask someone else (chevron)
  3. Add to chat
  4. Play selection
- Opens the responder menu aligned to the left edge of the toolbar.
- Keeps the existing selection-preserving pointer behavior.

## TTS sidecar

A small companion service, `piper-tts`, exposes an OpenAI-compatible
`POST /v1/audio/speech` endpoint to DeepTutor. It is not a replacement for the
DeepTutor backend; it is an HTTP TTS gateway:

- Loads Piper `en_GB-alba-medium` once and keeps it resident.
- Splits input by language run.
- English runs: Piper local synthesis.
- Chinese runs: Edge `zh-CN-XiaoxiaoNeural`, decoded to PCM with ffmpeg.
- Concatenates runs in order with a short pause and returns MP3.
- Returns `audio/mpeg`; supports the existing DeepTutor stream-token endpoint.

The sidecar is configured with a 2 GiB memory limit and two CPUs. An earlier
512 MiB limit was too small for some mixed-language requests and caused the
container to be OOM-killed; the 2 GiB limit is intentional. English-only
requests use only the local Piper path.

The deployment example lives in
`home-server/deploy/piper-tts/`. It contains no model files, API keys, or user
data. Replace the placeholder API key and model paths before use.

## Behavior and limits

- Most English replies start in roughly 0.3–0.5 seconds locally.
- Chinese runs depend on the Edge endpoint and typically take about 1.6 seconds
  to produce a complete short segment.
- A mixed test paragraph measured about 3.1–3.6 seconds end-to-end at the
  provider level. This is a deployment measurement, not a guarantee.
- If the first run is English, first sound is local and fast. If the first run
  is Chinese, the first sound waits for Edge.
- Prefetching keeps later English and Chinese runs from being serialized behind
  the whole paragraph, but Chinese still depends on network/Edge availability.
- Voice switches occur at language boundaries; a mixed sentence can change
  timbre mid-sentence. This is the trade-off for keeping English local and
  Chinese natural.
- The existing Edge TTS profile remains in the model catalog for manual
  rollback. There is no automatic provider fallback if Edge is unreachable.

## Validation performed

- `npm run build` with `/deeptutor` base path succeeded.
- Piper sidecar health check returned `ok`.
- Direct sidecar tests:
  - English-only: `audio/mpeg`, local path.
  - Chinese-only: `audio/mpeg`, Edge path.
  - Mixed: `audio/mpeg`, languages concatenated in order.
- DeepTutor `/api/voice/tts` and `/api/voice/tts/stream` returned 200 for
  English, Chinese, and mixed test text.
- A browser test on a mixed 1,581-character reply produced multiple 200
  read-aloud requests with no 502.
- The TTS sidecar remained healthy and did not hit its 2 GiB limit during the
  tested requests.

## Rollback

- Frontend: use the previous DeepTutor image tag recorded in the deployment
  notes.
- TTS provider: re-activate the `Microsoft Edge (free)` profile in the model
  catalog and restart the sidecar only if its configuration changed.
- Sidecar: the old sidecar image and quadlet are kept in the deployment backup
  directory; the model itself is outside this repository.
