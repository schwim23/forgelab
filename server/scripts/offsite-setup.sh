#!/bin/sh
# One-time setup of the off-site backup remotes: `make offsite-setup`.
# Writes ./rclone/rclone.conf (gitignored) with two remotes:
#   forgelab-s3     the S3 bucket, using a key limited to that bucket
#   forgelab-crypt  rclone crypt over forgelab-s3:<bucket>/forgelab, so S3 only ever
#                   holds encrypted names and contents
# If rclone.conf already has the forgelab-s3 remote (with a "# bucket = NAME" line),
# only the two encryption passwords are asked for. FORCE=1 starts from scratch.
# OFFSITE_S3_ENDPOINT (optional) points at an S3-compatible service instead of AWS.
# Secrets are read at hidden prompts and stored obscured; nothing is echoed or logged.
set -eu
umask 077

CONF=${RCLONE_CONFIG:-/config/rclone.conf}
FORCE=; [ "${1:-}" = "--force" ] && FORCE=1
if [ -z "$FORCE" ] && grep -q '^\[forgelab-crypt\]' "$CONF" 2>/dev/null; then
  echo "$CONF is already set up. To start over: make offsite-setup FORCE=1"
  exit 1
fi
HAVE_S3=
if [ -z "$FORCE" ] && grep -q '^\[forgelab-s3\]' "$CONF" 2>/dev/null; then
  BUCKET=$(sed -n 's/^# bucket = //p' "$CONF" | head -1)
  [ -n "$BUCKET" ] && HAVE_S3=1
fi

ask() { # ask VAR "prompt" [hidden]
  while :; do
    printf '%s: ' "$2"
    if [ -n "${3:-}" ]; then stty -echo 2>/dev/null || true; fi
    IFS= read -r v || v=
    if [ -n "${3:-}" ]; then stty echo 2>/dev/null || true; echo; fi
    [ -n "$v" ] && break
    echo "  (required)"
  done
  eval "$1=\$v"
}

ask_twice() { # ask_twice VAR "prompt"
  while :; do
    ask a "$2" hidden
    ask b "$2 (again)" hidden
    [ "$a" = "$b" ] && break
    echo "  did not match, try again"
  done
  eval "$1=\$a"
}

trap 'stty echo 2>/dev/null || true' EXIT INT TERM

echo "Forge Lab off-site backup setup (S3 + encryption)"
if [ -n "$HAVE_S3" ]; then
  echo "S3 access is already set up (bucket $BUCKET)."
  S3SECTION=$(sed -n '/^\[forgelab-s3\]/,/^\[/{/^\[forgelab-s3\]/p;/^\[/!p}' "$CONF")
else
  ask BUCKET "S3 bucket name"
  printf 'AWS region [us-east-1]: '; IFS= read -r REGION || REGION=; REGION=${REGION:-us-east-1}
  ask KEY_ID "Access key ID" hidden
  ask KEY_SECRET "Secret access key" hidden
  PROVIDER=AWS; [ -n "${OFFSITE_S3_ENDPOINT:-}" ] && PROVIDER=Other
  S3SECTION=$(cat <<EOF
[forgelab-s3]
# bucket = $BUCKET
type = s3
provider = $PROVIDER
env_auth = false
access_key_id = $KEY_ID
secret_access_key = $KEY_SECRET
region = $REGION
no_check_bucket = true
${OFFSITE_S3_ENDPOINT:+endpoint = $OFFSITE_S3_ENDPOINT
force_path_style = true}
EOF
)
fi
echo "Now two encryption passwords. Save BOTH in your password manager:"
echo "without them the copies in S3 can never be decrypted."
ask_twice PASS1 "Encryption password"
ask_twice PASS2 "Second password (salt)"

P1=$(printf '%s' "$PASS1" | rclone obscure -)
P2=$(printf '%s' "$PASS2" | rclone obscure -)

cat > "$CONF.tmp" <<EOF
$S3SECTION

[forgelab-crypt]
type = crypt
remote = forgelab-s3:$BUCKET/forgelab
filename_encryption = standard
directory_name_encryption = true
password = $P1
password2 = $P2
EOF
mv "$CONF.tmp" "$CONF"
unset KEY_SECRET PASS1 PASS2 a b S3SECTION

printf 'Checking access to the bucket... '
if rclone lsf "forgelab-s3:$BUCKET" --max-depth 1 >/dev/null 2>&1; then
  echo "ok"
  echo "Saved $CONF. Next: make offsite-now"
else
  echo "FAILED"
  echo "Saved $CONF, but the key could not list s3://$BUCKET."
  echo "Check the bucket name, region and the IAM policy, then: make offsite-setup FORCE=1"
  exit 1
fi
