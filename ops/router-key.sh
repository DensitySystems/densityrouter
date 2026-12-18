#!/bin/sh
# Export DENSITYROUTER_KEY for one set, then exec the command.
# The key is read from .env. It is not written to stdout or the unit file.
# Usage: router-key.sh SET command [args...]
# ROUTER_KEY_FILE overrides the .env path for a local test.
set -eu
if [ "$#" -lt 2 ]; then
  echo "router-key: set and command required" >&2
  exit 2
fi
set_name=$1
shift
suffix=$(printf '%s' "$set_name" | tr '[:lower:]-' '[:upper:]_')
var="DENSITYROUTER_KEY_${suffix}"
if [ -n "${ROUTER_KEY_FILE:-}" ]; then
  env_file=$ROUTER_KEY_FILE
else
  env_file=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)/.env
fi
if [ ! -f "$env_file" ]; then
  echo "router-key: env file missing" >&2
  exit 2
fi
mode=$(stat -c '%a' "$env_file")
if [ "$mode" != "600" ]; then
  echo "router-key: env mode" >&2
  exit 2
fi
value=$(awk -v key="$var" '
  /^[[:space:]]*#/ { next }
  /^[[:space:]]*$/ { next }
  {
    line = $0
    sub(/^[[:space:]]*export[[:space:]]+/, "", line)
    eq = index(line, "=")
    if (eq == 0) next
    name = substr(line, 1, eq - 1)
    gsub(/[[:space:]]/, "", name)
    if (name == key) {
      val = substr(line, eq + 1)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
      if (length(val) >= 2 && substr(val, 1, 1) == substr(val, length(val), 1) && (substr(val, 1, 1) == "\"" || substr(val, 1, 1) == "'\''"))
        val = substr(val, 2, length(val) - 2)
      print val
      exit
    }
  }
' "$env_file")
if [ -z "$value" ]; then
  echo "router-key: set missing" >&2
  exit 2
fi
export DENSITYROUTER_KEY="$value"
unset value
# Drop every set variable. Names only; the values are not printed.
names=$(python3 -c 'import os; print("\n".join(k for k in os.environ if k.startswith("DENSITYROUTER_KEY_")))')
for name in $names; do
  unset "$name"
done
exec "$@"
