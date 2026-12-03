[中文](README.md) · [English](README.en.md)

# DeepTutor home-server fork — English summary

> This is the `qiyuan233/DeepTutor` fork based on
> [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) v1.7.4. It contains
> technical changes for a local DeepTutor deployment. It is **not an official
> upstream release**.
>

## Branches

- `homeServer`: working branch with the custom changes. `main` mirrors this branch.
- `originalBackup`: official upstream `main` snapshot, used for the weekly
  upstream-vs-stored comparison.

## What is customized

| Date | Area | Change | Purpose |
| --- | --- | --- | --- |
| 2026-11-30 | Learning memory | Mastery-memory summarization runs asynchronously after the answer; uses the configured task model. | Avoid blocking replies and reasoning-token truncation. |
| 2026-11-30 | Local embedding | Ollama BGE-M3 F16, 1024 dimensions; the old Q4 profile has been removed. | Avoid remote embedding timeouts; resident local model. |
| 2026-11-30 | Retrieval reliability | BM25-only fallback when query embedding fails. | One failed vector query no longer breaks the whole retrieval turn. |
| 2026-11-30 | Reverse proxy | Next.js `basePath`, WebSocket, `/api`, and `/files` prefix handling. | Run normally under `/deeptutor`. |
| 2026-11-30 | Retrieval performance | An open chat WebSocket leases the knowledge-base index until the page closes. | Keep the index warm while the page is open. |
| 2026-11-30 | Stability | Timeout and multi-user hardening for the single-host deployment. | Fit an 8 GB home server. |
| 2026-11-30 | Skills | Selected EduHub skills installed into the admin catalog. | English homework, flashcards, reading, habits, tutoring, and lesson planning. |
| 2026-12-01 | Knowledge search | Added the read-only `knowledge_search` tool. | Search the local knowledge base from chat without writing data. |
| 2026-12-01 | Operations privacy | Moved weekly and operations reports out of the public web root into private files. | Reduce public exposure; reports remain host/Cockpit-only. |
| 2026-12-03 | Read-aloud | Language-aware segmented TTS: local Piper alba for English, Edge Xiaoxiao for Chinese; prefetch each language run; cancel synthesis on stop. | Low English latency, more natural Chinese, no full-paragraph wait. |
| 2026-12-03 | Selection toolbar | Order changed to Ask Dito / picker / Add to chat / Read aloud; menu aligned left. | Put Read at the far right and Ask Dito at the far left. |
| 2026-12-03 | Docs / repository | Added bilingual change docs; organized `main` / `homeServer` / `originalBackup`. | Clear roles for code, official snapshot, and the default branch. |

Detailed deployment notes: [home-server/README.md](home-server/README.md).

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
