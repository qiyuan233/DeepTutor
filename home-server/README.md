# Home-server DeepTutor customizations

This branch (`homeServer`) is a backup of the customizations used by
this home-server deployment. `originalBackup` stores the official upstream
snapshot; `main` is kept as a mirror of `homeServer`. It is based on the fork main at
`f6a45d6` (upstream `HKUDS/DeepTutor` v1.7.4 plus repository-maintainer CI
commits). It intentionally does **not** contain:

- API keys, model catalogs, cookies, or `.env` files;
- the `data/` directory, knowledge-base indexes, or chat history;
- personal documents or generated PDFs.

## What is customized

Bilingual change log: [English](CHANGELOG-20261203.md) · [中文](CHANGELOG-20261203.zh-CN.md).

### Frontend

- `web/next.config.js`: optional `DEEPTUTOR_WEB_BASE_PATH` basePath/assetPrefix
  for serving under `/deeptutor`.
- `web/lib/workspace-scope.ts`: prefix backend `/ws`, `/api`, `/files` URLs when
  a reverse proxy mounts the app under a prefix; match on the pathname only so
  `/ws?dt_workspace=...` is handled correctly.
- `web/components/voice/SpeechButton.tsx`: split a reply into short
  language runs, prefetch the next run, and play runs in order. English runs
  are capped at 120 characters and Chinese runs at 60 characters; the total is
  capped at 4,000. The component preserves stop, auto-play, playback-rate, and
  selection read-aloud behavior.

### Backend

- Mastery memory compression runs after the answer in a per-session background
  task; the summary uses the configured task model (`qwen-flash` on this
  deployment). Watermarks advance only after JSON validation.
- Local Ollama BGE-M3 embedding adapter: configurable `keep_alive` (default
  `-1`, resident) instead of the upstream hard-coded `5m`.
- BM25-only fallback when the query embedding is unavailable.
- KB index leasing: an open chat WebSocket pins the index until the page closes.
- Streaming/TTS and LLM timeout hardening used by the home-server deployment.
- Multi-user learning/knowledge access patches.
- `services/rag/index_lease.py` and the adaptive module manifest.

### TTS sidecar (2026-12-03)

`home-server/deploy/piper-tts/` contains the language-aware TTS gateway used by
this fork. It is a separate rootless container that exposes an OpenAI-style
`/v1/audio/speech` endpoint:

- English: local Piper `en_GB-alba-medium`.
- Chinese: Microsoft Edge `zh-CN-XiaoxiaoNeural`, decoded and concatenated with
  the English PCM before MP3 encoding.
- The gateway keeps the Piper model resident, uses a 2 GiB memory limit and two
  CPUs, and requires a bearer key from `PIPER_API_KEY`.
- Model files, the real API key, and all user data stay outside the repository.

See [CHANGELOG-20261203.md](CHANGELOG-20261203.md) and
[CHANGELOG-20261203.zh-CN.md](CHANGELOG-20261203.zh-CN.md) for the design,
limitations, and validation results.

### Deployment

`home-server/deploy/` contains copies of the systemd/quadlet/Caddy/metrics
configuration used on the home server. Review paths and users before applying
them to another machine.

## Deploy / verify

```sh
# Build and deploy the image using the normal DeepTutor release process.
# The home server uses:
#   localhost/deeptutor:1.7.4-adaptive
#   /data/services/deeptutor/data -> /app/data
#   Ollama BGE-M3 F16 on host network, endpoint http://169.254.1.2:11434/api/embed

# Backend sanity:
python -m compileall deeptutor
# Frontend:
cd web && npm run build
```

## Releases

The fork uses its own release tags, for example
`v1.7.4-home.20261203`. Pushing the tag triggers
`.github/workflows/home-release.yml`, which creates a GitHub Release with
generated commit notes:

```sh
cd /data/build/dt-fork-custom
git tag -a v1.7.4-home.20261203 -m "Markji export + course tutor"
git push ssh-fork v1.7.4-home.20261203
```

Release notes come from `home-server/releases/<tag>.md` when that file exists;
otherwise the workflow uses the annotated tag message as the incremental
summary and appends commits since the previous `v*-home*` tag (or the most
recent commits for the first release). Push an edited notes file to update the
existing Release via `.github/workflows/sync-release-notes.yml`.
Upstream Docker, PyPI, and desktop release workflows ignore tags containing
`-home`, so the fork does not publish upstream artifacts. Record the deployed
image ID, rollback image, and validation result in the notes file.

## Weekly maintenance report

`home-server/deploy/maintenance/weekly_check.py` collects read-only facts, and
`weekly_job.py` adds an AI analysis using the configured task model. A
**system** timer starts the job every **Friday at 23:00**, writes the report to
`/data/services/deeptutor/maintenance/reports/latest.md` (mode 600) and the
status to `/data/services/deeptutor/maintenance/weekly_state.json`, then powers
off the server. The report is private and is not served by the web root; after
Saturday power-on it is available from the host/Cockpit only.

The job deliberately leaves the server on if collection or the AI call fails,
so a failure can be inspected. It never merges, installs, or pushes anything.

Install:

```sh
sudo install -m 644 home-server/deploy/systemd/deeptutor-weekly-maintenance.* \
  /etc/systemd/system/
install -m 644 home-server/deploy/systemd/home-tasks.* \
  ~/.config/systemd/user/
sudo install -m 755 home-server/deploy/maintenance/weekly_check.py \
  /data/services/deeptutor/maintenance/weekly_check.py
sudo install -m 755 home-server/deploy/maintenance/weekly_job.py \
  /data/services/deeptutor/maintenance/weekly_job.py
install -m 755 home-server/deploy/maintenance/home_tasks.py \
  /data/services/deeptutor/maintenance/home_tasks.py
sudo systemctl daemon-reload
sudo systemctl enable --now deeptutor-weekly-maintenance.timer
systemctl --user daemon-reload
systemctl --user enable --now home-tasks.timer
```

`home-tasks.timer` refreshes `/data/www/tasks.json` every minute for the home
page. The old Sunday/Saturday user-report timer is disabled to avoid duplicate
runs.

## Rollback

The pre-change image and data backup are recorded on the server under
`/data/backups/deeptutor-20261130-local/`. Do not commit those backups.

## Skills

Selected community skills and the rationale are in
`home-server/skills-selected.json`. They are installed into the DeepTutor admin
catalog and granted to the learner account; community skills are not vendored
into this repository.

The local `course-tutor` skill is the exception: its source is
`home-server/skills/course-tutor/SKILL.md`, it is text-only (no scripts or
network access), and it is granted to the learner account alongside the hub
skills.
