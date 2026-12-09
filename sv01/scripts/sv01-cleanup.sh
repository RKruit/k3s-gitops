#!/usr/bin/env bash
# sv01 wekelijkse opruiming — procedure volgens skill devops/sv01-maintenance
# Regel: nooit docker image prune -a, nooit delete op backups/secrets/NFS.
#
# uv-cache: cleaner wordt alleen gedraaid als de cache boven CLEAN_ABOVE_MB zit
# of als de vrije ruimte onder MIN_FREE_MB zakt. Reden: `uv cache prune` levert
# géén df-winst op sv01 (alleen `uv cache clean` doet dat) en elke clean kost
# een re-download van ~6,8 GB. Drempels zijn via env te overschrijven (testen).
set -u
LOG="$HOME/.local/state/sv01-cleanup/cleanup.log"
mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1
echo "=== sv01-cleanup $(date -Is) ==="
df -h / | tail -1

CACHE="$HOME/.cache/uv"
CLEAN_ABOVE_MB="${CLEAN_ABOVE_MB:-8192}"   # 8 GB
MIN_FREE_MB="${MIN_FREE_MB:-25600}"        # 25 GB vrij
PAUSE_HELPER="$(cd "$(dirname "$0")" && pwd)/kuma-monitor-pause.py"
KUMA_MONITORS="5 9"                        # Hindsight API, PostgreSQL (pg0)
HEALTH_URL="http://127.0.0.1:9177/health"

cache_mb=$(du -sm "$CACHE" 2>/dev/null | awk '{print $1}')
cache_mb=${cache_mb:-0}
free_mb=$(df -m / | awk 'NR==2{print $4}')
echo "-- uv-cache ${cache_mb} MB, vrij ${free_mb} MB (drempel: >${CLEAN_ABOVE_MB} MB of <${MIN_FREE_MB} MB vrij)"

if [ "$cache_mb" -lt "$CLEAN_ABOVE_MB" ] && [ "$free_mb" -ge "$MIN_FREE_MB" ]; then
    echo "-- uv-cache clean overgeslagen (cache klein en schijf ruim)"
else
    echo "-- uv-cache clean: Kuma-monitors pauzeren ($KUMA_MONITORS)"
    "$PAUSE_HELPER" pause $KUMA_MONITORS || echo "   (pauzeren mislukt, doorgegaan)"

    echo "-- hindsight-api stoppen"
    sudo -n systemctl stop hindsight-api.service 2>/dev/null \
        || pkill -f "hindsight-api" 2>/dev/null || true
    sleep 3
    for i in $(seq 1 12); do
        sudo -n lsof "$CACHE/.lock" 2>/dev/null | grep -q . || break
        sleep 5
    done

    echo "-- uv cache clean"
    before_mb=$cache_mb
    free_before_mb=$(df -m / | awk 'NR==2{print $4}')
    if UV_LOCK_TIMEOUT=180 uv cache clean; then
        echo "clean OK"
    else
        echo "clean mislukt rc=$? — cache blijft staan"
    fi

    # hermes uv-cache (niets draait hieruit; guard ter controle)
    if ! pgrep -f "cache/uv/bin" >/dev/null 2>&1; then
        rm -rf "$HOME/.hermes/cache/uv"
        echo "hermes cache/uv gewist"
    fi

    echo "-- hindsight-api herstart"
    sudo -n systemctl start hindsight-api.service 2>/dev/null \
        || echo "LET OP: hindsight-api start mislukt"

    # wachten tot de daemon (en zijn pg0) weer luistert; uvx downloadt eerst
    for i in $(seq 1 30); do
        if curl -s -m 3 "$HEALTH_URL" 2>/dev/null | grep -q '"healthy"'; then
            echo "hindsight healthy na $((i*5))s"
            break
        fi
        sleep 5
    done
    if ! curl -s -m 3 "$HEALTH_URL" 2>/dev/null | grep -q '"healthy"'; then
        echo "LET OP: hindsight-api niet healthy na 150s (NRestarts=$(systemctl show -p NRestarts --value hindsight-api.service 2>/dev/null))"
    fi

    echo "-- Kuma-monitors hervatten ($KUMA_MONITORS)"
    "$PAUSE_HELPER" resume $KUMA_MONITORS || echo "   (hervatten mislukt — controleer Kuma)"
    after_mb=$(du -sm "$CACHE" 2>/dev/null | awk '{print $1+0}')
    free_after_mb=$(df -m / | awk 'NR==2{print $4}')
    echo "-- uv-cache: ${before_mb} MB -> ${after_mb} MB (na re-download); vrije ruimte ${free_before_mb} MB -> ${free_after_mb} MB"
fi

# --- logs ---
echo "-- journal vacuum"
sudo -n journalctl --vacuum-size=500M || echo "journal vacuum mislukt"

# --- pakketbeheer ---
echo "-- apt"
sudo -n apt-get clean || true
sudo -n apt-get autoremove -y -qq || true

# --- npm ---
echo "-- npm cache"
npm cache clean --force 2>/dev/null || true

# --- docker: uitsluitend dangling + build cache (NOOIT -a) ---
echo "-- docker dangling/build"
sudo -n docker image prune -f || true
sudo -n docker builder prune -f || true

# --- snap: uitgeschakelde oude revisies ---
echo "-- snap verwijderde revisies"
sudo -n snap list --all 2>/dev/null | awk '/disabled/{print $1, $3}' | while read -r name rev; do
    [ -n "$name" ] && [ -n "$rev" ] && sudo -n snap remove "$name" --revision="$rev" >/dev/null 2>&1 \
        && echo "  removed $name $rev"
done

echo "=== einde $(date -Is) ==="
df -h / | tail -1
echo
