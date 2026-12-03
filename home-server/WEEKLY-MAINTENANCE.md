# Weekly DeepTutor maintenance checklist

Run once a week, preferably while nobody is using the server.

1. **Fetch, do not merge blindly**
   - `git fetch upstream main --tags`
   - `git fetch fork originalBackup`
   - Compare **upstream main** with the stored **`originalBackup`** snapshot.
   - `originalBackup` contains official upstream code only; do not put custom
     DeepTutor changes in it. Refresh it only after a reviewed upstream sync.
   - Ignore maintainer-only CI/labeler commits unless they affect this fork.
   - Record product-code commits, migrations, release notes, and breaking changes.

2. **Review upstream for relevance**
   - Prefer the latest tagged release over unreleased main.
   - Check whether a change touches this deployment's custom areas:
     session context/memory, RAG/LlamaIndex, embedding, TTS, WebSocket/auth,
     multi-user access, frontend base path.
   - Read migrations and release notes before merging.
   - If a custom file conflicts, resolve manually; never discard the home-server
     behavior without a test.

3. **Review skills**
   - Browse https://eduhub.deeptutor.info/skills.
   - Prefer text-only `SKILL.md` packages with a passing hub verdict.
   - Reject skills that need shell execution, native binaries, or credentials
     unless there is a concrete need.
   - Check age suitability for the learner account.
   - Update `home-server/skills-selected.json` with refs, versions, and reason.

4. **Test**
   - `python -m compileall deeptutor`
   - `cd web && npm run build` when frontend changed.
   - Start a chat turn; verify `/deeptutor/ws` returns 101 through Caddy.
   - Query a KB after any embedding/index change.
   - Check service health and container memory/CPU.

5. **Backup and report**
   - Commit customizations on `homeServer`.
   - Push `homeServer` to the fork as the working backup.
   - `main` is kept as a mirror of `homeServer`; do not develop on `main`.
   - For a user-visible deployment, create and push a tag such as
     `v1.7.4-home.20261203`; `.github/workflows/home-release.yml` creates the
     GitHub Release automatically.
   - Report: upstream changes worth taking, skipped changes and why, skills
     added/skipped and why, test results, rollback image/data paths.
