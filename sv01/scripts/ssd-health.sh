#!/usr/bin/env bash
# ssd-health.sh — dagelijkse SMART-check op de systeemschijf, gepusht naar
# Uptime Kuma als dead-man's switch (monitor "SSD health").
#
# Waarom: de Kingston SH103S3120G (SSDNow V300) is een oude consumenten-SSD.
# De push-monitor alarmeert als deze check zelf stilvalt (~2 dagen stilte) én
# direct als een drempel gehaald wordt (status=down).
#
# Drempels: SSD_Life_Left <= 10 | health != PASSED | reallocated > 0 -> DOWN.
# Anders UP, met levensduur/writes/temp in de Kuma-melding.
#
# Draait als root (systemd-timer 04:40) — smartctl heeft root nodig.
# Ping-URL: /srv/sv01-secrets/kuma-push.env -> KUMA_PUSH_SSD_HEALTH_URL
set -uo pipefail

DEV="${SSD_DEV:-/dev/sda}"
ENV_FILE="/srv/sv01-secrets/kuma-push.env"
STATE_DIR="${STATE_DIR:-/var/lib/sv01-ssd-health}"
LOG="${STATE_DIR}/ssd-health.log"
WARN_LIFE="${WARN_LIFE:-10}"

mkdir -p "$STATE_DIR"

SMART="$(smartctl -A -H "$DEV" 2>/dev/null)"
if [ -z "$SMART" ]; then
    echo "$(date -Is) FOUT: geen smartctl-output voor $DEV" | tee -a "$LOG"
    exit 1
fi

# smartctl -A kolommen: 1=id 2=naam 3=flag 4=VALUE(genormaliseerd) ... 10=RAW
val() { awk -v n="$1" '$2==n {print $4}' <<<"$SMART"; }
raw() { awk -v n="$1" '$2==n {print $10}' <<<"$SMART"; }

HEALTH="$(grep -o 'self-assessment test result: [A-Z]*' <<<"$SMART" | awk '{print $NF}')"
LIFE="$(val SSD_Life_Left)"
[ -n "${LIFE:-}" ] && LIFE=$((10#$LIFE))   # 085 -> 85
WRITES="$(raw Lifetime_Writes_GiB)"
HOURS="$(raw Power_On_Hours_and_Msec | sed 's/[^0-9].*//')"
REALLOC="$(raw Reallocated_Event_Count)"
TEMP="$(raw Temperature_Celsius)"

STATUS="up"
REASON=""
if [ "${HEALTH:-UNKNOWN}" != "PASSED" ]; then
    STATUS="down"; REASON="health ${HEALTH:-?}"
fi
if [ -n "${LIFE:-}" ] && [ "$LIFE" -le "$WARN_LIFE" ] 2>/dev/null; then
    STATUS="down"; REASON="${REASON:+$REASON, }levensduur ${LIFE}% (drempel ${WARN_LIFE})"
fi
if [ -n "${REALLOC:-}" ] && [ "$REALLOC" -gt 0 ] 2>/dev/null; then
    STATUS="down"; REASON="${REASON:+$REASON, }reallocated ${REALLOC}"
fi

MSG="SSD ${DEV}: life ${LIFE:-?}% | writes ${WRITES:-?} GiB | ${HOURS:-?} h | temp ${TEMP:-?}C | health ${HEALTH:-?}"
[ -n "$REASON" ] && MSG="${MSG} | ALARM: ${REASON}"

URL=""
if [ -r "$ENV_FILE" ]; then
    URL="$(grep -o 'KUMA_PUSH_SSD_HEALTH_URL="[^"]*"' "$ENV_FILE" | head -1 | cut -d'"' -f2)"
fi
if [ -z "$URL" ]; then
    echo "$(date -Is) FOUT: KUMA_PUSH_SSD_HEALTH_URL ontbreekt in $ENV_FILE" | tee -a "$LOG"
    exit 1
fi

BASE="${URL%%\?*}"
MSG_ENC="$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$MSG")"
HTTP="$(curl -s -m 10 -o /dev/null -w '%{http_code}' "${BASE}?status=${STATUS}&msg=${MSG_ENC}&ping=")"

echo "$(date -Is) status=${STATUS} life=${LIFE:-?} writes=${WRITES:-?} hours=${HOURS:-?} temp=${TEMP:-?} push=${HTTP}${REASON:+ reason=${REASON}}" >>"$LOG"
tail -n 400 "$LOG" > "${LOG}.tmp" && mv "${LOG}.tmp" "$LOG"

if [ "$HTTP" != "200" ]; then
    echo "push mislukt (HTTP $HTTP)" >&2
    exit 1
fi
exit 0
