#!/bin/sh
# `npm run serve`: engine and gateway together in production mode. If one of them ends, the other is stopped too:
# launchd (docs/OPERATIONS.md, section 6) then starts both again.
cd "$(dirname "$0")/.." || exit 1
set -a
POCKET_CISO_ENV=production
NEXT_TELEMETRY_DISABLED=1  # also in package.json; this script starts next directly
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
