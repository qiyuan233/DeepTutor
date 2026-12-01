#!/usr/bin/env python3
"""Friday-night DeepTutor maintenance: collect, AI-analyze, publish, shutdown.

The script runs as a system service (root) from a systemd timer. It writes a
status file and a private Markdown report under the maintenance directory
(never the public web root), and then powers off only after a successful AI
analysis. ``--no-shutdown`` exists for manual testing and never powers off.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

MAINT = Path("/data/services/deeptutor/maintenance")
CATALOG = Path("/data/services/deeptutor/data/user/settings/model_catalog.json")
BACKUP_REPORT = Path("/data/backups/deeptutor-maintenance/reports/latest.md")
REPORT_DIR = MAINT / "reports"
STATE = MAINT / "weekly_state.json"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def hand_to_account_owner(path: Path) -> None:
    """Keep private reports readable by the human account, never by the web server."""
    try:
        import pwd

        owner = pwd.getpwnam("zeng")
        os.chown(path, owner.pw_uid, owner.pw_gid)
    except (KeyError, OSError):
        pass


def write_state(**fields) -> None:
    data = {"updated_at": now_iso(), **fields}
    MAINT.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=str(MAINT), prefix=".weekly-state.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.chmod(temporary, 0o644)
    os.replace(temporary, STATE)


def task_llm() -> tuple[str, str, str]:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    service = catalog["services"]["task"]
    profile = next(
        item for item in service["profiles"] if item.get("id") == service.get("active_profile_id")
    )
    model = next(
        item for item in profile["models"] if item.get("id") == service.get("active_model_id")
    )
    key = profile.get("api_key")
    if isinstance(key, list):
        key = next((item for item in key if item), "")
    base = str(profile.get("base_url") or "").rstrip("/")
    name = str(model.get("model") or "")
    if not key or not base or not name:
        raise RuntimeError("task model is not configured")
    return str(key), base, name


def analyze(report: str) -> str:
    key, base, model = task_llm()
    prompt = (
        "你是家庭 DeepTutor 服务器的维护助手。根据下面的只读周报，用中文给出简洁分析。\n"
        "只依据报告，不要编造。输出四节：\n"
        "1. 本周值得合入的产品更新（没有就明确写“没有”）；\n"
        "2. 建议新增、保留或跳过的技能及理由；\n"
        "3. 风险、回滚点和需要人工确认的事项；\n"
        "4. 给家长/学习者的后续建议。\n"
        "不要输出 API key、token、密码或内部路径之外的敏感信息。\n\n"
        f"周报：\n{report[:24000]}"
    )
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(
            {
                "model": model,
                "messages": [
                    {"role": "system", "content": "你是谨慎、具体的家庭服务器维护助手。"},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 2200,
            }
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "deeptutor-weekly-maintenance",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = json.load(response)
    content = payload["choices"][0]["message"]["content"]
    return str(content).strip()


def main() -> int:
    no_shutdown = "--no-shutdown" in sys.argv
    write_state(
        phase="collecting",
        status="running",
        started_at=now_iso(),
        report_url="",
        message="正在收集上游和技能中心信息…",
    )
    try:
        result = subprocess.run(
            [sys.executable, str(MAINT / "weekly_check.py")],
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )
        report = BACKUP_REPORT.read_text(encoding="utf-8")
        write_state(
            phase="analyzing",
            status="running",
            started_at=now_iso(),
            report_url="",
            message="信息已收集，AI 正在分析…",
        )
        analysis = analyze(report)
        combined = report.rstrip() + "\n\n---\n\n## AI 分析\n\n" + analysis + "\n"
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(REPORT_DIR, 0o700)
        report_file = REPORT_DIR / "latest.md"
        report_file.write_text(combined, encoding="utf-8")
        os.chmod(report_file, 0o600)
        hand_to_account_owner(REPORT_DIR)
        hand_to_account_owner(report_file)
        write_state(
            phase="done",
            status="success",
            started_at=None,
            finished_at=now_iso(),
            report_url="",
            message="AI 分析完成；周六可查看报告。",
            report_chars=len(combined),
        )
        print(result.stdout.strip())
        if not no_shutdown:
            # The report is durable on disk. Power off only after both the
            # collection and the AI analysis succeeded.
            subprocess.run(["/usr/bin/systemctl", "poweroff"], check=False)
        return 0
    except Exception as exc:  # noqa: BLE001 - leave the server on for diagnosis
        write_state(
            phase="failed",
            status="failed",
            started_at=None,
            finished_at=now_iso(),
            report_url="",
            message=f"{type(exc).__name__}: {str(exc)[:300]}",
        )
        print(f"weekly maintenance failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
