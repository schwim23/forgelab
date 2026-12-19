#!/usr/bin/env bash
# Are the MCP server's lines in .env there and well formed? Says ok or what's wrong, by name. Never a value.
# Usage, from server/: scripts/mcp-env-check.sh [file]
set -uo pipefail
file=${1:-.env} bad=0
[ -r "$file" ] || { echo "can't read $file"; exit 1; }

say() { printf '%-24s %s\n' "$1" "$2"; }
wrong() { say "$1" "WRONG: $2"; bad=1; }
value() { grep -E "^$1=" "$file" | tail -n 1 | cut -d= -f2-; }

check() {  # name, pattern, what it should look like
  local n; n=$(grep -cE "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=" "$file")
  if [ "$n" -eq 0 ]; then wrong "$1" "missing"; return 1; fi
  if [ "$n" -gt 1 ]; then wrong "$1" "there are $n lines for it; keep one"; return 1; fi
  if ! value "$1" | grep -qE "^($2)\$"; then wrong "$1" "should be $3, with no quotes or spaces"; return 1; fi
  say "$1" ok
}

check MCP_PUBLIC_URL 'https://forgelab-mcp\.[a-z0-9-]+\.ts\.net' 'https://forgelab-mcp.<tailnet>.ts.net'
check MCP_APPLE_SERVICES_ID '[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+' 'the Services ID'
check MCP_APPLE_TEAM_ID '[A-Z0-9]{10}' '10 capitals and digits'
check MCP_APPLE_KEY_ID '[A-Z0-9]{10}' '10 capitals and digits'
if check MCP_APPLE_KEY '[A-Za-z0-9+/]+=*' 'the .p8 file in base64 on one line' >/dev/null; then
  if value MCP_APPLE_KEY | openssl base64 -d -A 2>/dev/null | openssl pkey -noout -text 2>/dev/null | grep -qE 'prime256v1|P-256'
  then say MCP_APPLE_KEY ok; else wrong MCP_APPLE_KEY "it doesn't decode to an Apple .p8 key"; fi
else check MCP_APPLE_KEY '[A-Za-z0-9+/]+=*' 'the .p8 file in base64 on one line'; fi
check TS_AUTHKEY 'tskey-auth-[A-Za-z0-9-]+' 'a Tailscale auth key'
for p in MCP_DB_PASSWORD MCP_OAUTH_DB_PASSWORD MCP_WRITE_DB_PASSWORD; do check "$p" '[A-Za-z0-9]{16,}' '16 or more letters and digits'; done
same() { [ -n "$(value "$1")" ] && [ "$(value "$1")" = "$(value "$2")" ] && wrong "$1" "the same as $2"; }
same MCP_OAUTH_DB_PASSWORD MCP_DB_PASSWORD
same MCP_WRITE_DB_PASSWORD MCP_DB_PASSWORD
same MCP_WRITE_DB_PASSWORD MCP_OAUTH_DB_PASSWORD
bundle=$(value APPLE_BUNDLE_ID); bundle=${bundle:-com.schwim23.forgelab.app}
[ "$(value MCP_APPLE_SERVICES_ID)" != "$bundle" ] || wrong MCP_APPLE_SERVICES_ID "that's the app's own id"

mode=$(stat -c %a "$file" 2>/dev/null || stat -f %Lp "$file")
[ "$mode" = 600 ] && say "$file" "ok (600)" || wrong "$file" "its mode is $mode; run chmod 600"
[ "$bad" -eq 0 ] && echo "All good." || echo "Something is wrong: see above."
exit "$bad"
