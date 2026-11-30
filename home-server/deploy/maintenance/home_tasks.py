#!/usr/bin/env python3
"""Write a small, LAN-only snapshot of scheduled tasks for the home page.

The page is intentionally static; this script is the only writer and runs from
a one-minute systemd user timer. It includes system/user timers, DeepTutor's
own cron jobs, and any active knowledge-base reindex. No message bodies or
prompts are exported, only names, schedules, times, and status.
"""

from __future__ import annotations

from datetime import datetime, timezone
import glob
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile

OUTPUT = Path("/data/www/tasks.json")
DEEPTUTOR_DATA = Path("/data/services/deeptutor/data")
EPHEMERAL = re.compile(r"[0-9a-f]{32,}")


def iso_from_us(value: int | float | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value) / 1_000_000, tz=timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )
    except (ValueError, OSError, OverflowError):
        return None


def iso_from_ms(value: int | float | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value) / 1_000, tz=timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )
    except (ValueError, OSError, OverflowError):
        return None


def iso_from_seconds(value: int | float | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).astimezone().isoformat(
            timespec="seconds"
        )
    except (ValueError, OSError, OverflowError):
        return None


def run(args: list[str]) -> str:
    completed = subprocess.run(
        args,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    return completed.stdout


def timer_tasks(scope: str) -> list[dict]:
    command = ["systemctl"]
    if scope == "user":
        command.append("--user")
    command += ["list-timers", "--all", "--output=json", "--no-pager"]
    try:
        rows = json.loads(run(command) or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    tasks = []
    for row in rows:
        unit = str(row.get("unit") or "")
        if not unit.endswith(".timer") or EPHEMERAL.search(unit):
            continue
        service = str(row.get("activates") or "")
        show = (
            run(
                ["systemctl", *(["--user"] if scope == "user" else []), "show", service, "--no-pager"]
            )
            if service
            else ""
        )
        fields = {}
        for line in show.splitlines():
            key, separator, value = line.partition("=")
            if separator:
                fields[key] = value
        calendar = ""
        timer_show = run(
            ["systemctl", *(["--user"] if scope == "user" else []), "show", unit, "--no-pager"]
        )
        for line in timer_show.splitlines():
            if line.startswith("TimersCalendar="):
                calendar = line.partition("=")[2].strip("{} ")
                break
        calendar = calendar.split(" ; ", 1)[0].removeprefix("OnCalendar=")
        result = fields.get("Result") or ""
        state = fields.get("ActiveState") or ""
        sub = fields.get("SubState") or ""
        if not row.get("last"):
            last_status = "未运行"
        elif result == "success":
            last_status = "成功"
        elif result and result != "success":
            last_status = "失败"
        else:
            last_status = sub or "未运行"
        tasks.append(
            {
                "scope": "用户任务" if scope == "user" else "系统任务",
                "name": unit,
                "service": service,
                "schedule": calendar,
                "next": iso_from_us(row.get("next")),
                "last": iso_from_us(row.get("last")),
                "active": state,
                "last_status": last_status,
                "source": "systemd",
            }
        )
    return tasks


def deeptutor_cron_tasks() -> list[dict]:
    path = DEEPTUTOR_DATA / "cron" / "jobs.sqlite3"
    if not path.is_file():
        return []
    tasks = []
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT payload FROM cron_jobs").fetchall()
        connection.close()
    except (sqlite3.Error, OSError):
        return []
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        schedule = payload.get("schedule") if isinstance(payload.get("schedule"), dict) else {}
        kind = schedule.get("kind")
        if kind == "every":
            schedule_text = f"每 {int(schedule.get('every_seconds') or 0) // 60} 分钟"
        elif kind == "cron":
            schedule_text = str(schedule.get("expr") or "cron")
        else:
            schedule_text = str(kind or "一次性")
        state = payload.get("state") if isinstance(payload.get("state"), dict) else {}
        tasks.append(
            {
                "scope": "DeepTutor",
                "name": str(payload.get("name") or payload.get("id") or "定时任务"),
                "schedule": schedule_text,
                "next": iso_from_ms(state.get("next_run_at_ms") or payload.get("next_run_at_ms")),
                "last": iso_from_ms(state.get("last_run_at_ms")),
                "active": "enabled" if payload.get("enabled", True) else "disabled",
                "last_status": str(state.get("last_status") or "未运行"),
                "source": "deeptutor-cron",
            }
        )
    return tasks


def reindex_tasks() -> list[dict]:
    tasks = []
    for raw in glob.glob(str(DEEPTUTOR_DATA / "knowledge_bases" / "*" / ".indexing-run.json")):
        try:
            data = json.loads(Path(raw).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        state = str(data.get("state") or "")
        if state not in {"running", "queued"}:
            continue
        progress_path = Path(raw).with_name(".progress.json")
        message = ""
        try:
            message = str(json.loads(progress_path.read_text(encoding="utf-8")).get("message") or "")
        except (OSError, ValueError):
            pass
        tasks.append(
            {
                "scope": "DeepTutor",
                "name": f"知识库重建：{Path(raw).parent.name}",
                "schedule": "当前运行",
                "next": None,
                "last": iso_from_seconds(data.get("last_activity_at")),
                "active": state,
                "last_status": message or state,
                "source": "reindex",
            }
        )
    return tasks


def weekly_task() -> list[dict]:
    path = Path("/data/services/deeptutor/maintenance/weekly_state.json")
    if not path.is_file():
        return []
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    status = str(state.get("status") or "unknown")
    label = {"success": "成功", "failed": "失败", "running": "运行中"}.get(status, status)
    message = str(state.get("message") or label)
    return [
        {
            "scope": "本地服务器",
            "name": "每周维护报告",
            "schedule": "周五 23:00",
            "next": None,
            "last": state.get("updated_at"),
            "active": status,
            "last_status": label,
            "detail": message,
            "source": "weekly-maintenance",
            "url": "/maintenance/",
        }
    ]


def main() -> int:
    tasks = []
    errors = []
    for scope in ("user", "system"):
        try:
            tasks.extend(timer_tasks(scope))
        except Exception as exc:  # noqa: BLE001 - dashboard must stay alive
            errors.append(f"{scope} timers: {type(exc).__name__}")
    try:
        tasks.extend(deeptutor_cron_tasks())
    except Exception as exc:  # noqa: BLE001
        errors.append(f"deeptutor cron: {type(exc).__name__}")
    try:
        tasks.extend(reindex_tasks())
    except Exception as exc:  # noqa: BLE001
        errors.append(f"reindex: {type(exc).__name__}")
    try:
        tasks.extend(weekly_task())
    except Exception as exc:  # noqa: BLE001
        errors.append(f"weekly maintenance: {type(exc).__name__}")
    tasks.sort(key=lambda item: (item.get("next") is None, item.get("next") or "", item["name"]))
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tasks": tasks,
        "errors": errors,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=str(OUTPUT.parent), prefix=".tasks.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.chmod(temporary, 0o644)
    os.replace(temporary, OUTPUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
