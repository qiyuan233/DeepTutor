#!/usr/bin/env python3
"""Weekly, read-only DeepTutor maintenance report.

Collects enough facts for the next review without touching the running service:
upstream/fork commit state, latest release, and the EduHub catalog snapshot.
It never merges, installs, or pushes anything.
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import urllib.parse
import urllib.request

UPSTREAM = "HKUDS/DeepTutor"
FORK = "qiyuan233/DeepTutor"
EDUHUB = "https://eduhub.deeptutor.info/api/v1"
OUT_DIR = Path("/data/backups/deeptutor-maintenance/reports")
CURRENT_BASE = "v1.7.4"
SEARCHES = [
    "english",
    "vocabulary",
    "reading",
    "study plan",
    "小学",
    "flashcard",
    "language learning",
]


def get_json(url: str, timeout: int = 30):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "deeptutor-weekly-maintenance"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def commit_line(row: dict) -> str:
    commit = row.get("commit") or {}
    sha = str(row.get("sha") or "")[:10]
    message = str(commit.get("message") or "").splitlines()[0]
    date = str((commit.get("author") or {}).get("date") or "")
    return f"- `{sha}` {date} — {message}"


def main() -> int:
    now = datetime.now()
    report: list[str] = [
        f"# DeepTutor weekly maintenance report — {now:%Y-%m-%d %H:%M}",
        "",
        "> Read-only snapshot. No merge, install, or push was performed.",
        "",
        "## Upstream / fork",
        "",
    ]
    try:
        release = get_json(f"https://api.github.com/repos/{UPSTREAM}/releases/latest")
        report += [
            f"- Latest upstream release: **{release.get('tag_name')}** "
            f"({release.get('published_at')})",
        ]
    except Exception as exc:  # noqa: BLE001 - report must still be produced
        release = {}
        report.append(f"- Latest release lookup failed: `{type(exc).__name__}`")

    try:
        upstream_main = get_json(
            f"https://api.github.com/repos/{UPSTREAM}/commits?sha=main&per_page=1"
        )[0]
        fork_main = get_json(
            f"https://api.github.com/repos/{FORK}/commits?sha=main&per_page=1"
        )[0]
        report += [
            f"- Upstream main: `{str(upstream_main.get('sha'))[:10]}`",
            f"- Fork main: `{str(fork_main.get('sha'))[:10]}`",
            "",
        ]
    except Exception as exc:  # noqa: BLE001
        report.append(f"- Main-branch lookup failed: `{type(exc).__name__}`")
        report.append("")

    try:
        compare = get_json(
            f"https://api.github.com/repos/{UPSTREAM}/compare/"
            f"{urllib.parse.quote(str(release.get('tag_name') or CURRENT_BASE))}...main"
        )
        report += [
            f"- Commits since latest release: **{compare.get('total_commits', 0)}** "
            f"(ahead {compare.get('ahead_by', 0)}, behind {compare.get('behind_by', 0)})",
        ]
        for row in (compare.get("commits") or [])[:30]:
            report.append(commit_line(row))
    except Exception as exc:  # noqa: BLE001
        report.append(f"- Compare lookup failed: `{type(exc).__name__}`")
    report.append("")

    report += ["## EduHub snapshot", ""]
    try:
        catalog = get_json(f"{EDUHUB}/skills?limit=100")
        rows = catalog if isinstance(catalog, list) else next(
            (catalog.get(k) for k in ("skills", "results", "items") if isinstance(catalog.get(k), list)),
            [],
        )
        report.append(f"- Catalog rows: **{len(rows)}**")
        for query in SEARCHES:
            try:
                found = get_json(
                    f"{EDUHUB}/search?{urllib.parse.urlencode({'q': query, 'limit': 20})}"
                )
                items = found if isinstance(found, list) else next(
                    (
                        found.get(k)
                        for k in ("skills", "results", "items")
                        if isinstance(found.get(k), list)
                    ),
                    [],
                )
                report.append(f"- `{query}`: {len(items)} results")
            except Exception as exc:  # noqa: BLE001
                report.append(f"- `{query}`: lookup failed (`{type(exc).__name__}`)")
    except Exception as exc:  # noqa: BLE001
        report.append(f"- EduHub lookup failed: `{type(exc).__name__}`")
    report.append("")

    manifest = Path("/data/services/deeptutor/maintenance/selected-skills.json")
    if manifest.is_file():
        report += ["## Currently selected local skills", "", "```json"]
        report.append(manifest.read_text(encoding="utf-8").strip()[:8000])
        report += ["```", ""]

    report += [
        "## Next review",
        "",
        "1. Read upstream commit messages and release notes; decide whether any",
        "   product-code change is relevant to the home-server custom areas.",
        "2. Review EduHub changes and keep the selected set small.",
        "3. Test before merging; never force-push.",
        "4. Push only after a backup branch/bundle exists.",
        "",
    ]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    text = "\n".join(report)
    path = OUT_DIR / f"{now:%Y-%m-%d}.md"
    path.write_text(text + "\n", encoding="utf-8")
    (OUT_DIR / "latest.md").write_text(text + "\n", encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
