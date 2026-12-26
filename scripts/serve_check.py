"""What serve.sh says at the start: a port in use, a missing model, or that all is ready."""
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

PORT, ENGINE_PORT = int(os.environ["PORT"]), int(os.environ["ENGINE_PORT"])


def in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ready() -> str:
    for _ in range(60):
        time.sleep(1)
        if in_use(PORT) and in_use(ENGINE_PORT):
            break
    else:
        return "Noch nicht bereit nach 60 Sekunden, siehe Meldungen oben."
    try:  # the first request creates the database: `npm run accounts` works from now on
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/v1", timeout=30).close()
    except urllib.error.HTTPError as e:
        return f"Pocket CISO ist gestartet, aber nicht benutzbar: {json.load(e).get('error')} Die Einzelheiten stehen in den Meldungen oben."
    with urllib.request.urlopen(f"http://127.0.0.1:{ENGINE_PORT}/health", timeout=30) as r:
        state = json.load(r)
    note = state.get("error") or ("Sprachmodell verbunden." if state["ollama"]["connected"] else
                                  "Das Sprachmodell ist nicht erreichbar: Es gibt nur Fundstellen, keine Antworten. Läuft Ollama?")
    accounts = "" if state["accounts"] else " Noch keine persönlichen Konten: npm run accounts -- add name@firma.at L3"
    return f"Pocket CISO läuft auf http://localhost:{PORT}. {note}{accounts}"


if sys.argv[1] == "ports":
    if busy := [p for p in (PORT, ENGINE_PORT) if in_use(p)]:
        sys.exit(f"Schon belegt: Port {' und '.join(map(str, busy))}. Läuft Pocket CISO schon? Andere Ports: PORT und ENGINE_PORT in der .env.")
else:
    print(ready(), flush=True)
