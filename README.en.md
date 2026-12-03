# DeepTutor home-server fork — English summary

> This is the `qiyuan233/DeepTutor` fork based on
> [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) v1.7.4. It contains
> technical changes for a local DeepTutor deployment. It is **not an official
> upstream release**.
>
> [中文 README](README.md)

## Branches

- `homeServer`: working branch with the custom changes. `main` mirrors this branch.
- `originalBackup`: official upstream `main` snapshot, used for the weekly
  upstream-vs-stored comparison.

## What is customized

| Area | Change | Purpose |
| --- | --- | --- |
| Learning memory | Mastery-memory summarization runs asynchronously after the answer; uses the configured task model. | Avoid blocking replies and reasoning-token truncation. |
| Local embedding | Ollama BGE-M3 F16, 1024 dimensions; the old Q4 profile has been removed. | Avoid remote embedding timeouts; resident local model. |
| Retrieval reliability | BM25-only fallback when query embedding fails. | One failed vector query no longer breaks the whole retrieval turn. |
| Read-aloud | Language-aware segmented TTS: English uses a local Piper British voice, Chinese uses Edge Xiaoxiao; the next language run is prefetched. | Keep English latency low while allowing natural Chinese. |
| Reverse proxy | Next.js `basePath`, WebSocket, `/api`, and `/files` prefix handling. | Run normally under `/deeptutor`. |
| Retrieval performance | An open chat WebSocket leases the knowledge-base index until the page closes. | Keep the index warm while the page is open. |
| Stability | Timeout and multi-user hardening for the single-host deployment. | Fit an 8 GB home server. |
| Skills | Selected EduHub skills installed into the admin catalog. | English homework, flashcards, reading, habits, tutoring, and lesson planning. |

Detailed deployment notes: [home-server/README.md](home-server/README.md).

2026-12-03 read-aloud and selection-toolbar changes:
[English changelog](home-server/CHANGELOG-20261203.md) ·
[Chinese changelog](home-server/CHANGELOG-20261203.zh-CN.md).

## Architecture

- **DeepTutor**: Next.js frontend and FastAPI backend, rootless Podman, data at
  `/data/services/deeptutor/data`.
- **Caddy**: public entry point; DeepTutor is mounted at `/deeptutor/`.
- **Ollama**: local BGE-M3 embeddings, host network, resident model.
- **Piper TTS sidecar**: separate rootless container; local
  `en_GB-alba-medium` for English, Edge `zh-CN-XiaoxiaoNeural` for Chinese,
  concatenated by language run.

This branch does not include API keys, model catalogs, cookies, chat history,
knowledge-base data, generated documents, or personal files.

## Quick checks

```sh
# Backend syntax
python -m compileall deeptutor

# Frontend build (Node required)
cd web && npm run build
```

For deployment, rollback, weekly maintenance, and the sidecar example, read
[`home-server/README.md`](home-server/README.md) and
[`home-server/deploy/piper-tts/`](home-server/deploy/piper-tts/).

## Upstream and license

- Upstream: https://github.com/HKUDS/DeepTutor
- Upstream documentation: https://deeptutor.info
- License: Apache License 2.0. Upstream copyright remains with HKUDS/DeepTutor
  and its contributors; modifications in this branch are released under the
  same license.
