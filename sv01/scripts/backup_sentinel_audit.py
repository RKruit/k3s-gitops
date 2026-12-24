#!/usr/bin/env python3
"""Onafhankelijke integriteitscontrole van de VM-back-ups op de NAS.

Gebruikt de Hermes-plugin backup-sentinel (read-only: gzip-stroom, tar-structuur,
onveilige paden, versheid) op de nieuwste vm-YYYYMMDD.tar.gz in
/mnt/nas/hermes_shared/backups/vm, en pusht de uitslag als metrics naar
VictoriaMetrics zodat de n8n-flow "Back-up - verificatie" er een oordeel over
kan vellen.

Draait als user rkruit (de plugin hoort bij diens Hermes-installatie):
  systemd-timer backup-sentinel-audit.timer, dagelijks 05:20 (na vm-backup 04:10
  en backup-verify 05:10).

Handmatig: /opt/sv01-config/sv01/scripts/backup_sentinel_audit.py [--dry-run]

Exit: 0 = archief OK, 1 = niet OK (audit gaf MISSING/STALE/INVALID/LIMIT/
ERROR/TIMEOUT), 2 = de controle kon zelf niet lopen.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path

HERMES_HOME = "/home/rkruit/.hermes"
HERMES = f"{HERMES_HOME}/hermes-agent/.hermes/bin/hermes"
TARGET = Path("/mnt/nas/hermes_shared/backups/vm")
SCRATCH = Path("/home/rkruit/.cache/bs-scratch")
PREFIX = "vm-"
VM_IMPORT_URL = "http://127.0.0.1:8428/api/v1/import/prometheus"
STATE_DIR = Path("/home/rkruit/.local/state/sv01-backup-verify")
STATE_FILE = STATE_DIR / "sentinel.json"
TIMEOUT_S = 900

CHECK_NAMES = ("freshness", "gzip", "tar", "required", "sqlite")


def push(text: str) -> None:
    req = urllib.request.Request(
        VM_IMPORT_URL, data=text.encode(), headers={"Content-Type": "text/plain"}
    )
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - loopback
        resp.read()


def main(argv: list[str]) -> int:
    dry_run = "--dry-run" in argv
    now = int(time.time())
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        STATE_DIR.chmod(0o700)
    except OSError:
        pass

    status = "ERROR"
    reason = "not_run"
    selected = None
    checks: dict[str, str] = {}
    exit_code = None

    if not TARGET.is_dir():
        reason = "target_missing"
    else:
        try:
            proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [
                    HERMES,
                    "backup-sentinel",
                    str(TARGET),
                    "--scratch-dir",
                    str(SCRATCH),
                    "--prefix",
                    PREFIX,
                    "--archive-only",
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=TIMEOUT_S,
                check=False,
            )
            exit_code = proc.returncode
            try:
                report = json.loads(proc.stdout.strip().splitlines()[-1])
            except (json.JSONDecodeError, IndexError):
                reason = "unparsable_report"
            else:
                status = str(report.get("status", "ERROR"))
                reason = str(report.get("reason") or "")
                selected = report.get("selected_date")
                checks = {k: str(v) for k, v in (report.get("checks") or {}).items()}
        except subprocess.TimeoutExpired:
            reason = "audit_timeout"
        except OSError as exc:
            reason = f"exec_failed: {exc.__class__.__name__}"

    ok = 1 if status == "OK" else 0
    age_s = 0
    if selected:
        try:
            age_s = max(0, now - int(
                datetime.combine(date.fromisoformat(str(selected)), datetime.min.time()).timestamp()
            ))
        except ValueError:
            age_s = 0

    lines = [
        f"backup_sentinel_ok {ok}",
        f"backup_sentinel_run_timestamp {now}",
        f"backup_sentinel_exit_code {exit_code if exit_code is not None else -1}",
        f"backup_sentinel_archive_age_seconds {age_s}",
    ]
    for name in CHECK_NAMES:
        value = checks.get(name, "not_run")
        lines.append(f'backup_sentinel_check_ok{{check="{name}"}} {1 if value == "ok" else 0}')
        lines.append(f'backup_sentinel_check_state{{check="{name}",state="{value}"}} 1')

    payload = "\n".join(lines) + "\n"
    result = {
        "status": status,
        "reason": reason,
        "selected_date": selected,
        "checks": checks,
        "exit_code": exit_code,
        "archive_age_seconds": age_s,
        "target": str(TARGET),
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }

    if dry_run:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        print(payload)
        return 0 if status == "OK" else 1

    try:
        push(payload)
    except Exception as exc:  # noqa: BLE001 - melden, niet stuklopen
        result["push_error"] = f"{exc.__class__.__name__}: {exc}"

    STATE_FILE.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(f"backup-sentinel: {status}" + (f" ({reason})" if reason and reason != "ok" else ""))
    return 0 if status == "OK" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
