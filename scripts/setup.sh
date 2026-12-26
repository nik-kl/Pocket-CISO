#!/bin/sh
# Installation and update: packages, build and, the first time, a .env with random secrets, readable only by this user. An existing .env stays as it is.
cd "$(dirname "$0")/.." || exit 1
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "Python 3.12 oder neuer wird gebraucht." >&2; exit 1; }
npm ci --no-audit --no-fund || exit 1
# stop the running system first: its packages are replaced
[ -x engine/.venv/bin/python ] || python3 -m venv engine/.venv || exit 1
engine/.venv/bin/pip install -q --disable-pip-version-check -r engine/requirements.txt || exit 1
if [ -e .env ]; then
  echo ".env gibt es schon, sie bleibt unverändert."
else
  umask 077
  engine/.venv/bin/python - <<'PY' || exit 1
import re, secrets
from pathlib import Path
text = Path(".env.example").read_text(encoding="utf-8")
Path(".env").write_text(re.sub(r"<replace-with-[^>]*>", lambda _: secrets.token_hex(32), text), encoding="utf-8")
PY
  echo ".env angelegt. POCKET_CISO_SECRET daraus getrennt verwahren: Ohne diesen Wert lässt sich keine Sicherung prüfen."
fi
npm run build || exit 1
echo "Fertig. Starten mit: npm run serve"
