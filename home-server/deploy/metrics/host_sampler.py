#!/usr/bin/env python3
"""Lightweight host/container sampler for DeepTutor daytime diagnosis.

Writes one JSON object per line to:
  /data/services/deeptutor/metrics/host-YYYYMMDD.jsonl

No application data or chat content is read.  Only /proc, cgroup and statvfs
counters are sampled.  The sampler is intentionally dependency-free and is
meant to run as the `zeng` systemd user service `deeptutor-metrics.service`.
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import socket
import sys
import time
from pathlib import Path

INTERVAL_SECONDS = 10
RETENTION_DAYS = 14
OUT_DIR = Path("/data/services/deeptutor/metrics")
CGROUP_ROOT = Path(
    "/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/deeptutor.service"
)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _int(path: Path) -> int | None:
    raw = _read(path)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _meminfo() -> dict[str, int]:
    out: dict[str, int] = {}
    raw = _read(Path("/proc/meminfo"))
    if not raw:
        return out
    for line in raw.splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out[name] = int(parts[0])
    return out


def _psi(path: str) -> dict[str, float | int | None]:
    raw = _read(Path(path))
    result: dict[str, float | int | None] = {}
    if not raw:
        return result
    for line in raw.splitlines():
        kind, _, rest = line.partition(" ")
        if kind not in ("some", "full"):
            continue
        for key, value in re.findall(r"(avg10|avg60|avg300|total)=([0-9.]+)", rest):
            result[f"{kind}_{key}"] = float(value) if key != "total" else int(float(value))
    return result


def _cpu_times() -> tuple[int, int] | None:
    raw = _read(Path("/proc/stat"))
    if not raw:
        return None
    for line in raw.splitlines():
        if line.startswith("cpu "):
            fields = [int(x) for x in line.split()[1:]]
            # user nice system idle iowait irq softirq steal guest guest_nice
            total = sum(fields[:8])
            idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
            return total, idle
    return None


def _net_totals() -> tuple[int, int] | None:
    raw = _read(Path("/proc/net/dev"))
    if not raw:
        return None
    rx = tx = 0
    for line in raw.splitlines()[2:]:
        name, _, rest = line.partition(":")
        if name.strip() == "lo":
            continue
        fields = rest.split()
        if len(fields) >= 9:
            rx += int(fields[0])
            tx += int(fields[8])
    return rx, tx


def _parse_cgroup_cpu_stat(raw: str | None) -> dict[str, int]:
    out: dict[str, int] = {}
    if not raw:
        return out
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def _cgroup_info(path: Path) -> dict[str, float | int | None]:
    mem_cur = _int(path / "memory.current")
    mem_max = _read(path / "memory.max")
    cpu = _parse_cgroup_cpu_stat(_read(path / "cpu.stat"))
    events = _parse_cgroup_cpu_stat(_read(path / "memory.events"))
    return {
        "mem_current_mb": round(mem_cur / 1048576, 1) if mem_cur is not None else None,
        "mem_max_mb": round(int(mem_max) / 1048576, 1)
        if mem_max and mem_max.isdigit()
        else None,
        "pids": _int(path / "pids.current"),
        "cpu_usage_usec": cpu.get("usage_usec"),
        "oom": events.get("oom"),
        "oom_kill": events.get("oom_kill"),
    }


def _payload_cgroup() -> Path | None:
    found = sorted(glob.glob(str(CGROUP_ROOT / "libpod-payload-*")))
    return Path(found[0]) if found else None


def _cleanup(today: str) -> None:
    cutoff = time.time() - RETENTION_DAYS * 86400
    for item in OUT_DIR.glob("host-*.jsonl"):
        if item.name == f"host-{today}.jsonl":
            continue
        try:
            if item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


def _sample(prev_cpu, prev_net, prev_cg_cpu, prev_payload_cpu) -> dict:
    now = dt.datetime.now().astimezone()
    mem = _meminfo()
    cpu = _cpu_times()
    net = _net_totals()
    parent = _cgroup_info(CGROUP_ROOT)
    payload_path = _payload_cgroup()
    payload = _cgroup_info(payload_path) if payload_path else {}

    cpu_pct = iowait_pct = None
    if cpu and prev_cpu:
        d_total = cpu[0] - prev_cpu[0]
        d_idle = cpu[1] - prev_cpu[1]
        if d_total > 0:
            cpu_pct = round(100.0 * (d_total - d_idle) / d_total, 2)
    raw_stat = _read(Path("/proc/stat"))
    if raw_stat:
        for line in raw_stat.splitlines():
            if line.startswith("cpu "):
                fields = [int(x) for x in line.split()[1:]]
                if prev_cpu and len(fields) > 4:
                    # iowait delta relative to total delta isn't available here;
                    # use the current cumulative share as a coarse indicator.
                    total = sum(fields[:8])
                    iowait_pct = round(100.0 * fields[4] / total, 2) if total else None
                break

    rx_bps = tx_bps = None
    if net and prev_net:
        rx_bps = max(0, int((net[0] - prev_net[0]) / INTERVAL_SECONDS))
        tx_bps = max(0, int((net[1] - prev_net[1]) / INTERVAL_SECONDS))

    def cg_cpu_pct(now_usage, prev_usage):
        if now_usage is None or prev_usage is None:
            return None
        delta = now_usage - prev_usage
        if delta < 0:
            return None
        return round(100.0 * delta / (INTERVAL_SECONDS * 1_000_000), 2)

    st = os.statvfs("/data")
    total_gb = st.f_blocks * st.f_frsize / 1073741824
    used_pct = 100.0 * (st.f_blocks - st.f_bfree) / st.f_blocks if st.f_blocks else None

    load = os.getloadavg()
    return {
        "ts": now.isoformat(timespec="seconds"),
        "epoch": round(now.timestamp(), 3),
        "host": socket.gethostname(),
        "uptime_s": int(float((_read(Path("/proc/uptime")) or "0").split()[0])),
        "load": [round(x, 2) for x in load],
        "cpu": {
            "count": os.cpu_count(),
            "pct": cpu_pct,
            "iowait_pct_cum": iowait_pct,
            "total": cpu[0] if cpu else None,
        },
        "mem": {
            "total_mb": round(mem.get("MemTotal", 0) / 1024, 1),
            "avail_mb": round(mem.get("MemAvailable", 0) / 1024, 1),
            "free_mb": round(mem.get("MemFree", 0) / 1024, 1),
            "cached_mb": round(mem.get("Cached", 0) / 1024, 1),
            "swap_total_mb": round(mem.get("SwapTotal", 0) / 1024, 1),
            "swap_free_mb": round(mem.get("SwapFree", 0) / 1024, 1),
            "dirty_mb": round(mem.get("Dirty", 0) / 1024, 1),
            "writeback_mb": round(mem.get("Writeback", 0) / 1024, 1),
        },
        "psi": {
            "cpu": _psi("/proc/pressure/cpu"),
            "memory": _psi("/proc/pressure/memory"),
            "io": _psi("/proc/pressure/io"),
        },
        "disk": {"data_total_gb": round(total_gb, 1), "data_used_pct": round(used_pct, 1) if used_pct is not None else None},
        "net": {"rx_bps": rx_bps, "tx_bps": tx_bps},
        "deeptutor_cgroup": {**parent, "cpu_pct": cg_cpu_pct(parent.get("cpu_usage_usec"), prev_cg_cpu)},
        "payload_cgroup": {**payload, "cpu_pct": cg_cpu_pct(payload.get("cpu_usage_usec"), prev_payload_cpu)},
    }


def main() -> int:
    os.umask(0o077)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prev_cpu = None
    prev_net = None
    prev_cg_cpu = None
    prev_payload_cpu = None
    current_day = None
    fh = None

    print(f"deeptutor host sampler started, out={OUT_DIR}, interval={INTERVAL_SECONDS}s", flush=True)
    while True:
        today = dt.datetime.now().strftime("%Y%m%d")
        if today != current_day:
            if fh:
                fh.close()
            _cleanup(today)
            fh = open(OUT_DIR / f"host-{today}.jsonl", "a", encoding="utf-8", buffering=1)
            current_day = today
            print(f"writing host-{today}.jsonl", flush=True)

        cpu_now = _cpu_times()
        net_now = _net_totals()
        parent_now = _cgroup_info(CGROUP_ROOT)
        payload_path = _payload_cgroup()
        payload_now = _cgroup_info(payload_path) if payload_path else {}
        try:
            row = _sample(prev_cpu, prev_net, prev_cg_cpu, prev_payload_cpu)
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            fh.flush()
        except Exception as exc:  # keep the sampler alive no matter what
            print(f"sample failed: {exc}", file=sys.stderr, flush=True)

        prev_cpu = cpu_now
        prev_net = net_now
        prev_cg_cpu = parent_now.get("cpu_usage_usec")
        prev_payload_cpu = payload_now.get("cpu_usage_usec")
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
