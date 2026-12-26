"""Writes docs/KOMPONENTEN.md: third-party packages and models with their licences. Run after a package update:
engine/.venv/bin/python scripts/components.py"""
from __future__ import annotations

import importlib.metadata as metadata
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "KOMPONENTEN.md"
HEAD = """# Komponenten und Lizenzen

Fremde Pakete und Modelle, die Pocket CISO nutzt. Erzeugt mit `engine/.venv/bin/python scripts/components.py`, nicht von Hand ändern.
Die Lizenzen sind die Angaben der Pakete selbst, keine Rechtsberatung. Pocket CISO selbst steht unter der Lizenz in `LICENSE`.
Die Pakete und Modelle liegen nicht im Repository (nur die Schriften), `npm run setup` und `ollama pull` laden sie von den Anbietern.

Zu beachten, wenn das System fertig installiert weitergegeben wird:

- **LGPL-3.0:** `sharp` bringt die Bibliothek `libvips` mit (über Next.js, für Bildverkleinerung; Pocket CISO nutzt sie nicht).
- **MPL-2.0:** `certifi` und das Bauwerkzeug `lightningcss`: Änderungen an deren Dateien müssten offengelegt werden, wir ändern nichts.
- **CC-BY-4.0:** `caniuse-lite` (Browserdaten) verlangt die Nennung der Quelle: caniuse.com.

## Modelle und Laufzeit

Angaben der Modellseiten, geprüft am 26.12.2026. Digests stehen in `docs/OPERATIONS.md`, Abschnitt 2.

| Name | Zweck | Lizenz |
|---|---|---|
| [Qwen3-30B-A3B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-30B-A3B-Instruct-2507) | Antwort- und Prüfmodell | Apache-2.0 |
| [Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct) | Ausweichprofil | Apache-2.0 |
| [bge-m3](https://huggingface.co/BAAI/bge-m3) | Suche (Einbettungen) | MIT |

## Schriften

Liegen als Dateien in `src/app/fonts/`, Lizenztext in `OFL.txt` daneben.

| Name | Lizenz |
|---|---|
| [Instrument Sans](https://github.com/Instrument/instrument-sans) | OFL-1.1 |
| [Source Serif 4](https://github.com/adobe-fonts/source-serif) | OFL-1.1 |

Dazu werden Ollama, Node.js und Python gebraucht; sie werden getrennt installiert und bringen eigene Lizenzen mit.
"""


def npm() -> tuple[list, list]:
    """(shipped, build only). One line for the variants of a package per operating system."""
    shipped, build = {}, {}
    for path, p in json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))["packages"].items():
        if path:
            name = re.sub(r"-(darwin|linux|linuxmusl|win32|freebsd|android|aix|netbsd|openbsd|sunos|wasm32|webcontainers)(-.*)?$", "-*", path.rpartition("node_modules/")[2])
            (build if p.get("dev") or p.get("devOptional") else shipped).setdefault((name, p["version"]), set()).add(p.get("license", "?"))
    return tuple([(n, v, "; ".join(sorted(ls))) for (n, v), ls in sorted(d.items())] for d in (shipped, build))


def python() -> list:
    """What constraints.txt pins; the licence from the installed package."""
    rows = []
    for name, version in re.findall(r"^([\w.-]+)==(\S+)", (ROOT / "engine" / "constraints.txt").read_text(encoding="utf-8"), re.M):
        m = metadata.metadata(name)
        classifiers = [c.rpartition(" :: ")[2] for c in m.get_all("Classifier") or [] if c.startswith("License")]
        rows.append((name, version, m.get("License-Expression") or m.get("License") or ", ".join(classifiers) or "?"))
    return rows


def render() -> str:
    shipped, build = npm()
    out = HEAD
    for title, rows in (("Oberfläche und Gateway (npm)", shipped), ("Engine (Python)", python()), ("Nur zum Bauen und Prüfen (npm)", build)):
        out += f"\n## {title}\n\n| Paket | Version | Lizenz |\n|---|---|---|\n" + "".join(f"| `{n}` | {v} | {l} |\n" for n, v, l in rows)
    return out


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)} geschrieben")
