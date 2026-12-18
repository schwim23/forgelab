#!/bin/bash
# Nightly pg_dump of the Forge Lab database into ./backups, keeping BACKUP_KEEP_DAYS days.
# Runs as the `backup` service; `make backup-now` runs one dump immediately.
set -euo pipefail
umask 077  # dumps readable only by the owner

BACKUP_DIR=/backups
BACKUP_AT=${BACKUP_AT:-03:15}
KEEP=${BACKUP_KEEP_DAYS:-14}

dump() {
  local stamp file
  stamp=$(date +%Y-%m-%d_%H%M)
  file="$BACKUP_DIR/forgelab_$stamp.dump"
  pg_dump --format=custom --file="$file.partial"
  mv "$file.partial" "$file"
  find "$BACKUP_DIR" -maxdepth 1 -name 'forgelab_*.dump' -mtime +"$((KEEP - 1))" -delete
  echo "$(date -Is) wrote $file ($(du -h "$file" | cut -f1))"
}

if [[ "${1:-}" == "--once" ]]; then
  dump
  exit 0
fi

echo "$(date -Is) backups at $BACKUP_AT daily, keeping $KEEP days"
while true; do
  now=$(date +%s)
  next=$(date -d "today $BACKUP_AT" +%s)
  (( next <= now )) && next=$(date -d "tomorrow $BACKUP_AT" +%s)
  sleep $(( next - now ))
  dump || echo "$(date -Is) backup FAILED" >&2
done
