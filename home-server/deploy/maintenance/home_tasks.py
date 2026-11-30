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

# Plain-language notes shown under each task. Keep these user-facing: the
# reader is not assumed to know systemd or DeepTutor internals.
NOTES = {
    "deeptutor-weekly-maintenance.timer": "周五 23:00 生成周报、AI 分析，成功后自动关机",
    "home-tasks.timer": "每分钟刷新本页的任务状态",
    "deeptutor-maintenance.timer": "旧的周报定时器（已停用）",
    "man-db.timer": "更新 man 帮助手册的索引数据库",
    "apt-daily.timer": "每天检查可用的系统软件更新",
    "apt-daily-upgrade.timer": "自动安装已配置的系统安全更新",
    "dpkg-db-backup.timer": "备份软件包数据库，便于系统恢复",
    "logrotate.timer": "轮换系统日志，防止日志占满磁盘",
    "systemd-tmpfiles-clean.timer": "清理临时目录和过期缓存",
    "e2scrub_all.timer": "检查 ext4 文件系统是否有损坏",
    "fstrim.timer": "通知 SSD 做 TRIM，保持写入性能",
}
PRIORITIES = {
    "deeptutor-weekly-maintenance.timer": 100,
    "每周维护报告": 95,
    "知识库重建": 90,
    "reindex": 90,
    "50分钟学习提醒": 80,
    "deeptutor-cron": 75,
    "apt-daily-upgrade.timer": 70,
    "apt-daily.timer": 65,
    "fstrim.timer": 55,
    "logrotate.timer": 50,
    "dpkg-db-backup.timer": 45,
    "e2scrub_all.timer": 40,
    "man-db.timer": 30,
    "systemd-tmpfiles-clean.timer": 25,
    "home-tasks.timer": 10,
}


def enrich(task: dict) -> dict:
    name = str(task.get("name") or "")
    unit = str(task.get("service") or "")
    source = str(task.get("source") or "")
    if source == "systemd":
        category = "system"
        note = NOTES.get(name) or NOTES.get(unit) or "系统定时维护任务"
    else:
        category = "non-system"
        if source == "weekly-maintenance":
            note = "周五生成周报，AI 分析；成功后自动关机"
        elif source == "reindex":
            note = "把知识库重新向量化，完成后才能用新 embedding 检索"
        elif source == "deeptutor-cron":
            note = "DeepTutor 内设置的定时提醒/任务"
        else:
            note = "DeepTutor 业务定时任务"
    task["category"] = category
    task["note"] = note
    task["priority"] = PRIORITIES.get(name, PRIORITIES.get(source, 20))
    return task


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
    tasks = [enrich(task) for task in tasks]
    category_order = {"system": 0, "non-system": 1}
    tasks.sort(
        key=lambda item: (
            category_order.get(item.get("category"), 2),
            -int(item.get("priority") or 0),
            item.get("next") is None,
            item.get("next") or "",
            item.get("name") or "",
        )
    )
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
