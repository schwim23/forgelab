#!/bin/sh
# Copies the nightly dumps in ./backups to S3, encrypted, once a day.
# Runs as the `offsite` service (rclone image). rclone.conf lives in ./rclone (gitignored,
# never in the backup) and holds two remotes, written by `make offsite-setup`:
# `forgelab-s3` (the bucket) and `forgelab-crypt` (rclone crypt over it).
# Without that file it just logs and waits.
#   offsite.sh --once   copy now and exit
set -eu

REMOTE=${OFFSITE_REMOTE:-forgelab-crypt:}
AT=${OFFSITE_AT:-03:45}
KEEP_DAYS=${OFFSITE_KEEP_DAYS:-60}
LOG=/tmp/offsite.$$.log
trap 'rm -f "$LOG"' EXIT

run() {
  if ! rclone listremotes 2>/dev/null | grep -qx "$REMOTE"; then
    echo "$(date -Iseconds) offsite: remote $REMOTE not configured yet; see server/README.md, Off-site copies"
    return 1
  fi
  # copy, never sync: a dump pruned locally stays off-site until KEEP_DAYS.
  # Into a file, not a pipe: piped into tail, a failed copy looked like a good one.
  if ! rclone copy /backups "$REMOTE" --include 'forgelab_*.dump' --immutable --stats-one-line -v >"$LOG" 2>&1; then
    tail -5 "$LOG"
    echo "$(date -Iseconds) offsite: S3 copy FAILED" >&2
    return 1
  fi
  tail -2 "$LOG"
  if ! rclone delete "$REMOTE" --min-age "${KEEP_DAYS}d" --include 'forgelab_*.dump'; then
    echo "$(date -Iseconds) offsite: copied, but deleting copies over $KEEP_DAYS days FAILED" >&2
    return 1
  fi
  echo "$(date -Iseconds) offsite: $(rclone lsf "$REMOTE" --include 'forgelab_*.dump' | wc -l) dumps off-site"
}

if [ "${1:-}" = "--once" ]; then
  run
  exit $?
fi

echo "$(date -Iseconds) offsite copies at $AT daily, keeping $KEEP_DAYS days off-site"
while true; do
  now=$(date +%s)
  # busybox date: next AT today or tomorrow
  next=$(date -d "$(date +%Y-%m-%d) $AT" +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  run || echo "$(date -Iseconds) offsite copy FAILED or not configured" >&2
done
