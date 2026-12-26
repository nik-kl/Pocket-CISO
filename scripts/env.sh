#!/bin/sh
# Runs a command with the values from .env: sh scripts/env.sh <command>. A value that is already set wins, e.g. POCKET_CISO_DATA_DIR of a copy.
cd "$(dirname "$0")/.." || exit 1
env_file="${POCKET_CISO_ENV_FILE:-./.env}"  # the tests must not touch the real data
case "$env_file" in */*) ;; *) env_file="./$env_file" ;; esac
if [ -f "$env_file" ]; then
  if grep -nE '^[A-Z_0-9]+=<' "$env_file" >&2; then echo "In $env_file stehen noch Platzhalter (Zeilen oben)." >&2; exit 1; fi
  given=$(export -p)
  set -a
  . "$env_file" || exit 1
  eval "$given"
  set +a
elif [ ! -e "$env_file" ] && [ -z "$POCKET_CISO_SECRET$POCKET_CISO_DEMO$POCKET_CISO_DEMO_MODE" ]; then
  echo "Es gibt noch keine Konfiguration. Zuerst: npm run setup" >&2; exit 1
fi
exec "$@"
