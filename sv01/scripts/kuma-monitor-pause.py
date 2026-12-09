#!/home/rkruit/.hermes/venvs/monitoring/bin/python3
"""Pauzeer/hervat Kuma-monitors rond een korte onderhoudsstop.

Gebruik: kuma-monitor-pause.py pause|resume <id> [<id> ...]

Waarom: de uv-cache-clean stopt hindsight-api en de re-download van ~6,8 GB
duurt langer dan Kuma's tolerantie (maxretries 3 ≈ 3 min); zonder pauze geeft
dat een spookalarm plus een webhook-triage-run. Monitors 5 (Hindsight API) en
9 (PostgreSQL pg0) zijn degenen die van die daemon afhangen.

Fouten zijn niet fataal: de aanroeper gaat gewoon door met de opruiming.
"""
from __future__ import annotations

import subprocess
import sys
import time

import socketio

CREDS = "/srv/sv01-secrets/kuma-admin.env"
URL = "http://127.0.0.1:3001"


def read_creds() -> dict[str, str]:
    out = subprocess.run(["sudo", "-n", "cat", CREDS], capture_output=True, text=True)
    creds: dict[str, str] = {}
    for line in out.stdout.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, _, value = line.partition("=")
            creds[key.strip()] = value.strip()
    return creds


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] not in ("pause", "resume"):
        print("gebruik: kuma-monitor-pause.py pause|resume <id> [...]", file=sys.stderr)
        return 2
    action = "pauseMonitor" if sys.argv[1] == "pause" else "resumeMonitor"
    ids = [int(a) for a in sys.argv[2:] if a.isdigit()]

    creds = read_creds()
    if not creds.get("KUMA_ADMIN_USER"):
        print("kuma: geen credentials, overgeslagen", file=sys.stderr)
        return 1

    sio = socketio.Client()
    try:
        sio.connect(URL, wait_timeout=20)
        time.sleep(1.0)  # first call straight after connect acks too early
        login = sio.call(
            "login",
            ({"username": creds["KUMA_ADMIN_USER"],
              "password": creds["KUMA_ADMIN_PASSWORD"],
              "token": None},),
            timeout=15,
        )
        if not login.get("ok"):
            print(f"kuma: login mislukt ({login})", file=sys.stderr)
            return 1
        for mid in ids:
            try:
                res = sio.call(action, (mid,), timeout=15)
                print(f"kuma {action} {mid} -> {res}")
            except Exception as exc:  # noqa: BLE001 - nooit de opruiming laten falen
                print(f"kuma {action} {mid} fout: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"kuma verbinding mislukt: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            sio.disconnect()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
