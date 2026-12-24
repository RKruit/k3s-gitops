#!/usr/bin/env bash
# vm_backup.sh — nachtelijke snapshot van de VictoriaMetrics-store naar de NAS.
#
# Waarom: vm-data staat wel op NFS (/volume1/k8sv2/vm-data), maar er lag geen
# enkele kopie van de Daikin/energie-historie — een verkeerde delete of een
# corrupte index is dan definitief. Dit script maakt via de snapshot-API een
# consistente hardlink-snapshot, tart die naar
# /mnt/nas/hermes_shared/backups/vm, controleert het archief en pusht de
# uitkomst als metrics terug VictoriaMetrics in (n8n/Kuma kunnen er daarna op
# alarmeren).
#
# Handmatig: sudo /opt/sv01-config/sv01/scripts/vm_backup.sh
set -euo pipefail

VM_URL="http://127.0.0.1:8428"
CONTAINER="sv01-victoria-metrics"
DEST="/mnt/nas/hermes_shared/backups/vm"
KEEP=7
STATE_DIR="/var/lib/sv01-backup"
LOG="$STATE_DIR/vm-backup.log"
IMPORT_URL="$VM_URL/api/v1/import/prometheus"
STAMP="$(date +%Y%m%d)"   # datum-only: backup-sentinel matcht PREFIXYYYYMMDD.tar.gz
OUT="$DEST/vm-$STAMP.tar.gz"
START="$(date +%s)"

mkdir -p "$DEST" "$STATE_DIR"

log() { echo "$(date -Is) $*" | tee -a "$LOG"; }

push() {
  printf '%s\n' "$@" | curl -sf -X POST --data-binary @- "$IMPORT_URL" >/dev/null || true
}

fail() {
  log "FOUT: $*"
  push "vm_backup_ok 0" "vm_backup_last_failure_timestamp_seconds $(date +%s)"
  exit 1
}

# --- snapshot -------------------------------------------------------------
SNAP="$(curl -sf -X POST "$VM_URL/snapshot/create" \
        | python3 -c 'import sys,json; print(json.load(sys.stdin)["snapshot"])')" \
  || fail "snapshot/create mislukt"
[ -n "$SNAP" ] || fail "snapshot/create gaf geen snapshotnaam"

# NB: snapshot/delete is state-changing -> POST (GET geeft 400).
cleanup() { curl -sf -X POST "$VM_URL/snapshot/delete?snapshot=$SNAP" >/dev/null 2>&1 || true; }
trap cleanup EXIT

log "snapshot $SNAP aangemaakt"

# --- archief --------------------------------------------------------------
# -h: de snapshotmap bevat SYMLINKS naar data/{big,small,indexdb}/snapshots/<snap>;
# zonder -h schrijft tar alleen de links (archief van ~300 bytes).
docker exec "$CONTAINER" tar -czhf - -C /data/snapshots "$SNAP" > "$OUT.tmp" \
  || { rm -f "$OUT.tmp"; fail "tar van snapshot mislukt"; }
mv "$OUT.tmp" "$OUT"

gzip -t "$OUT" || fail "archief is niet leesbaar (gzip -t)"

LIST="$STATE_DIR/.vm-backup-list"
tar -tzf "$OUT" > "$LIST" || fail "archief kan niet worden uitgepakt"
for must in "$SNAP/data/indexdb" "$SNAP/data/big" "$SNAP/metadata"; do
  grep -q "^$must" "$LIST" || fail "verwacht pad ontbreekt in archief: $must"
done
FILES="$(wc -l < "$LIST")"
rm -f "$LIST"

SIZE="$(stat -c %s "$OUT")"
DUR="$(( $(date +%s) - START ))"

# --- retentie -------------------------------------------------------------
REMOVED=0
while read -r old; do
  [ -n "$old" ] || continue
  rm -f "$old" && REMOVED=$((REMOVED + 1))
done < <(ls -1t "$DEST"/vm-*.tar.gz 2>/dev/null | tail -n +$((KEEP + 1)))
[ "$REMOVED" -gt 0 ] && log "opgeruimd: $REMOVED oud archief/archieven"

COUNT="$(ls -1 "$DEST"/vm-*.tar.gz 2>/dev/null | wc -l)"
AGE="$(stat -c %Y "$OUT")"

log "OK: $OUT ($((SIZE / 1024 / 1024)) MiB, $FILES bestanden, ${DUR}s, $COUNT archieven)"

push \
  "vm_backup_ok 1" \
  "vm_backup_timestamp_seconds $AGE" \
  "vm_backup_size_bytes $SIZE" \
  "vm_backup_duration_seconds $DUR" \
  "vm_backup_files_total $FILES" \
  "vm_backup_archives_total $COUNT"
