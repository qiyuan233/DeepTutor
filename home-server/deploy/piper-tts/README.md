# Piper / Edge TTS gateway

This optional sidecar gives DeepTutor an OpenAI-compatible
`POST /v1/audio/speech` endpoint:

- English runs: local Piper `en_GB-alba-medium`.
- Chinese runs: Microsoft Edge `zh-CN-XiaoxiaoNeural`.
- Runs are concatenated in the original order and returned as MP3.

It is an HTTP gateway, not a replacement for the DeepTutor backend.

## Build

The English model is **not** committed to this repository. Download it into a
directory outside the repository:

```sh
mkdir -p /srv/piper-tts/models
curl -fL \
  https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium/en_GB-alba-medium.onnx \
  -o /srv/piper-tts/models/en_GB-alba-medium.onnx
curl -fL \
  https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium/en_GB-alba-medium.onnx.json \
  -o /srv/piper-tts/models/en_GB-alba-medium.onnx.json
```

Build and run using `piper-tts.container.example` as a template. Replace:

- `PIPER_API_KEY=CHANGE_ME` with a private bearer key;
- the model volume path;
- the image tag, if desired.

The container needs outbound HTTPS for the Chinese Edge path. English-only
requests stay local.

## Health

```sh
curl -fsS http://127.0.0.1:5002/health
```

## Notes

- `PIPER_MAX_CHARS` is a hard input limit.
- `PIPER_ZH_VOICE` selects the Edge Chinese voice.
- A 2 GiB memory limit is recommended; a much smaller limit can OOM-kill the
  model process on mixed-language inputs.
- The sidecar never stores request text or audio.
