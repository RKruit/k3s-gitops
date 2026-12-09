#!/usr/bin/env python3
"""host_stats — duwt host-cijfers naar VictoriaMetrics (elke 5 min).

Waarom: n8n draait in een container en kan niet bij de docker-socket of /proc
van de host. Dit script draait als root op de host en zet de paar getallen die
het dagrapport (n8n) en Grafana nodig hebben in VM, zodat er één bron van
waarheid blijft:

  host_mem_used_pct            geheugengebruik in %
  host_disk_root_used_pct      gebruik van / in %
  host_disk_root_free_gb       vrije ruimte op / in GB
  host_load1                   load average (1 min)
  docker_containers_total      aantal containers
  docker_containers_running    aantal met State=running
  docker_container_problem{name=...} 1  -> alleen voor niet-running of unhealthy

Gebruik: host_stats.py [--dry-run]
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import urllib.request

VM_IMPORT_URL = "http://127.0.0.1:8428/api/v1/import/prometheus"


def read_mem_used_pct() -> float | None:
    try:
        info: dict[str, int] = {}
        with open("/proc/meminfo") as f:
            for line in f:
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0])
        total = info["MemTotal"]
        avail = info.get("MemAvailable", info.get("MemFree", 0))
        return round(100.0 * (total - avail) / total, 1)
    except Exception:
        return None


def read_load1() -> float | None:
    try:
        with open("/proc/loadavg") as f:
            return float(f.read().split()[0])
    except Exception:
        return None


def docker_containers() -> list[dict]:
    try:
        out = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}"],
            capture_output=True, text=True, timeout=20, check=True,
        ).stdout
    except Exception:
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        name, state, status = parts[0], parts[1], parts[2]
        rows.append({"name": name, "state": state.lower(), "status": status})
    return rows


def build_lines() -> list[str]:
    ts = int(time.time() * 1000)
    lines: list[str] = []

    mem = read_mem_used_pct()
    if mem is not None:
        lines.append(f"host_mem_used_pct {mem} {ts}")

    try:
        du = shutil.disk_usage("/")
        lines.append(f"host_disk_root_used_pct {round(100.0 * du.used / du.total, 1)} {ts}")
        lines.append(f"host_disk_root_free_gb {round(du.free / 1024**3, 1)} {ts}")
    except Exception:
        pass

    load = read_load1()
    if load is not None:
        lines.append(f"host_load1 {load} {ts}")

    rows = docker_containers()
    if rows:
        running = sum(1 for r in rows if r["state"] == "running")
        lines.append(f"docker_containers_total {len(rows)} {ts}")
        lines.append(f"docker_containers_running {running} {ts}")
        for r in rows:
            status = r["status"].lower()
            state = r["state"]
            problem = False
            if state == "running":
                problem = "unhealthy" in status
            elif state in ("restarting", "dead", "paused", "removing"):
                problem = True
            elif state == "exited":
                # One-shot init-containers horen te stoppen: alleen een
                # niet-nul exitcode is een probleem ("Exited (0) 2 hours ago").
                code = 0
                if "exited (" in status:
                    try:
                        code = int(status.split("exited (")[1].split(")")[0])
                    except Exception:
                        code = 0
                problem = code != 0
            if problem:
                safe = r["name"].replace('"', "")
                lines.append(f'docker_container_problem{{name="{safe}"}} 1 {ts}')
        # probleem-series van vorige runs opruimen kan niet per punt; de query
        # in n8n gebruikt daarom last_over_time(...[10m]) zodat een opgelost
        # probleem na 10 minuten uit het beeld valt.
    return lines


def push(lines: list[str]) -> int:
    body = "\n".join(lines) + "\n"
    req = urllib.request.Request(
        VM_IMPORT_URL, data=body.encode(), method="POST",
        headers={"Content-Type": "text/plain"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status


def main() -> int:
    lines = build_lines()
    if not lines:
        print("niets te pushen", file=sys.stderr)
        return 1
    if "--dry-run" in sys.argv:
        print("\n".join(lines))
        return 0
    status = push(lines)
    print(f"pushed {len(lines)} lines (HTTP {status})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
