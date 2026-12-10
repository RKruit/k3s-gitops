#!/usr/bin/env python3
"""Onafhankelijke controle van de Hermes-back-up op de NAS.

Kijkt niet naar wat hermes_backup.sh zelf zegt, maar naar het archief:
bestaat het, hoe oud is het, hoe groot, en kan het écht gelezen worden
(gpg --decrypt | tar -tz) met de verwachte paden erin. Pusht de uitkomst als
metrics naar VictoriaMetrics, zodat n8n er een oordeel over kan vellen
(flow "Back-up - verificatie").

Draaien: systemd-timer backup-verify.timer (dagelijks 05:10).
Handmatig: sudo /opt/sv01-config/sv01/scripts/backup_verify.py [--dry-run]
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

DEST = Path("/mnt/nas/hermes_shared/backups/hermes")
PASSFILE = "/srv/sv01-secrets/backup-passphrase"
STATE_FILE = Path("/var/lib/sv01-backup/verify.json")
VM_IMPORT_URL = "http://127.0.0.1:8428/api/v1/import/prometheus"
SERVICE = "hermes-backup.service"

# Paden die in elk archief moeten zitten (zonder leidende slash; tar strippt die).
EXPECTED = [
    "srv/sv01-secrets/n8n-mcp.env",
    "srv/sv01-secrets/authelia.env",
    "home/rkruit/.hermes/config.yaml",
    "home/rkruit/.hermes/.env",
    "home/rkruit/.hermes/skills",
    "home/rkruit/.hermes/memories",
    "home/rkruit/.hermes/cron/jobs.json",
]


def archives() -> list[Path]:
    try:
        return sorted(DEST.glob("hermes-*.tar.gz.gpg"))
    except OSError:
        return []


def list_members(archive: Path) -> tuple[list[str], int]:
    """Decrypt + tar -tz; geeft (leden, hoogste exitcode)."""
    p1 = subprocess.Popen(
        ["gpg", "--batch", "--quiet", "--decrypt", "--passphrase-file", PASSFILE, str(archive)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    members: list[str] = []
    try:
        p2 = subprocess.Popen(
            ["tar", "-tzf", "-"], stdin=p1.stdout,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )
    finally:
        if p1.stdout is not None:
            p1.stdout.close()
    assert p2.stdout is not None
    for line in p2.stdout:
        name = line.rstrip("\n")
        if name:
            members.append(name.lstrip("./"))
    p2.wait()
    p1.wait()
    return members, max(p1.returncode, p2.returncode)


def missing_expected(members: list[str]) -> list[str]:
    have = set(members)
    missing = []
    for exp in EXPECTED:
        if exp in have:
            continue
        prefix = exp + "/"
        if any(m.startswith(prefix) for m in members):
            continue
        missing.append(exp)
    return missing


def job_info() -> tuple[float | None, bool]:
    """(leeftijd in seconden van de laatste start, resultaat ok)."""
    try:
        out = subprocess.run(
            ["systemctl", "show", SERVICE, "--timestamp=unix",
             "-p", "ExecMainStartTimestamp", "-p", "Result", "-p", "ExecMainStatus"],
            capture_output=True, text=True, timeout=15,
        ).stdout
    except Exception:
        return None, False
    started = None
    result_ok = False
    for line in out.splitlines():
        if line.startswith("ExecMainStartTimestamp=@"):
            try:
                started = int(line.split("@", 1)[1])
            except ValueError:
                started = None
        elif line.startswith("Result="):
            result_ok = line.split("=", 1)[1].strip() == "success"
        elif line.startswith("ExecMainStatus="):
            try:
                if int(line.split("=", 1)[1]) != 0:
                    result_ok = False
            except ValueError:
                pass
    age = None if started is None else max(0, int(time.time()) - started)
    return age, result_ok


def main() -> int:
    ts = int(time.time())
    started_at = time.time()
    files = archives()
    reason = ""
    members: list[str] = []
    missing: list[str] = []
    newest: Path | None = files[-1] if files else None
    age_s = None
    size = 0

    if newest is None:
        reason = "geen archief gevonden (NAS niet gemount of back-up nooit gelukt)"
    else:
        st = newest.stat()
        age_s = max(0, int(ts - st.st_mtime))
        size = st.st_size
        members, rc = list_members(newest)
        if rc != 0 or not members:
            reason = f"archief {newest.name} niet leesbaar (gpg/tar exit {rc})"
        else:
            missing = missing_expected(members)
            if missing:
                reason = "verwachte paden ontbreken: " + ", ".join(missing)

    job_age, job_ok = job_info()
    ok = reason == "" and job_ok
    if not job_ok and not reason:
        reason = "laatste back-upjob is niet geslaagd"

    state = {
        "checked_at": ts,
        "ok": ok,
        "reason": reason,
        "newest": newest.name if newest else None,
        "archive_age_seconds": age_s,
        "size_bytes": size,
        "archives_total": len(files),
        "members_total": len(members),
        "expected_missing": missing,
        "job_age_seconds": job_age,
        "job_result_ok": job_ok,
        "duration_seconds": round(time.time() - started_at, 2),
    }
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state, indent=1) + "\n")
    except OSError as exc:
        print(f"waarschuwing: kan {STATE_FILE} niet schrijven: {exc}", file=sys.stderr)

    lines = [
        f'backup_verify_ok {1 if ok else 0} {ts}',
        f'backup_verify_timestamp {ts} {ts}',
        f'backup_archives_total {len(files)} {ts}',
        f'backup_members_total {len(members)} {ts}',
        f'backup_expected_missing {len(missing)} {ts}',
        f'backup_job_result_ok {1 if job_ok else 0} {ts}',
    ]
    if age_s is not None:
        lines.append(f"backup_archive_age_seconds {age_s} {ts}")
        lines.append(f"backup_archive_size_bytes {size} {ts}")
    if job_age is not None:
        lines.append(f"backup_job_age_seconds {job_age} {ts}")

    print(json.dumps(state, indent=1))
    if "--dry-run" in sys.argv:
        print("\n".join(lines))
        return 0 if ok else 1

    body = "\n".join(lines) + "\n"
    try:
        req = urllib.request.Request(
            VM_IMPORT_URL, data=body.encode(), method="POST",
            headers={"Content-Type": "text/plain"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(f"gepusht: {len(lines)} metrics (HTTP {resp.status})")
    except Exception as exc:
        print(f"FOUT: push naar VictoriaMetrics mislukt: {exc}", file=sys.stderr)
        return 1

    if not ok:
        print(f"FOUT: back-up niet in orde — {reason}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
