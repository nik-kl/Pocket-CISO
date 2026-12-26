#!/bin/sh
# Engine and gateway together in production mode with the values from .env. If one of them ends, the other is stopped too:
# launchd (docs/OPERATIONS.md, section 6) then starts both again.
cd "$(dirname "$0")/.." || exit 1
set -a
env_file="${POCKET_CISO_ENV_FILE:-./.env}"  # the tests must not touch the real data
if [ -f "$env_file" ]; then . "$env_file" || exit 1; fi
POCKET_CISO_ENV=production
PORT="${PORT:-3000}"
ENGINE_PORT="${ENGINE_PORT:-8000}"
PYTHON_BACKEND_URL="http://127.0.0.1:$ENGINE_PORT"
set +a
engine/.venv/bin/python scripts/serve_check.py ports || exit 1
[ -f .next/BUILD_ID ] || npm run build || exit 1

stop() { trap - EXIT; kill $engine $gateway $check 2>/dev/null; wait; }
trap stop EXIT
trap 'exit 0' INT TERM
PORT="$ENGINE_PORT" engine/.venv/bin/python -m engine.api & engine=$!
node node_modules/next/dist/bin/next start -H 127.0.0.1 & gateway=$!
engine/.venv/bin/python scripts/serve_check.py ready & check=$!
while kill -0 $engine 2>/dev/null && kill -0 $gateway 2>/dev/null; do sleep 2 & wait $!; done
if kill -0 $engine 2>/dev/null; then echo "Gateway beendet, die Engine wird gestoppt." >&2; else echo "Engine beendet, das Gateway wird gestoppt." >&2; fi
exit 1
