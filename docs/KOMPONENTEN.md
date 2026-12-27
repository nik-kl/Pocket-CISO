# Komponenten und Lizenzen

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

## Oberfläche und Gateway (npm)

| Paket | Version | Lizenz |
|---|---|---|
| `@emnapi/runtime` | 1.11.3 | MIT |
| `@img/colour` | 1.1.0 | MIT |
| `@img/sharp-*` | 0.35.5 | Apache-2.0; Apache-2.0 AND LGPL-3.0-or-later; Apache-2.0 AND LGPL-3.0-or-later AND MIT |
| `@img/sharp-libvips-*` | 1.3.4 | LGPL-3.0-or-later |
| `@next/env` | 16.4.5 | MIT |
| `@next/swc-*` | 16.4.5 | MIT |
| `@swc/helpers` | 0.5.23 | Apache-2.0 |
| `baseline-browser-mapping` | 2.11.30 | Apache-2.0 |
| `caniuse-lite` | 1.0.30001817 | CC-BY-4.0 |
| `client-only` | 0.0.1 | MIT |
| `lucide-react` | 1.60.0 | ISC |
| `nanoid` | 3.3.20 | MIT |
| `next` | 16.4.5 | MIT |
| `picocolors` | 1.1.1 | ISC |
| `postcss` | 8.5.23 | MIT |
| `react` | 19.3.1 | MIT |
| `react-dom` | 19.3.1 | MIT |
| `scheduler` | 0.28.0 | MIT |
| `semver` | 7.8.6 | ISC |
| `sharp` | 0.35.5 | Apache-2.0 |
| `source-map-js` | 1.2.2 | BSD-3-Clause |
| `styled-jsx` | 5.1.6 | MIT |
| `tslib` | 2.8.1 | 0BSD |

## Engine (Python)

| Paket | Version | Lizenz |
|---|---|---|
| `annotated-doc` | 0.0.7 | MIT |
| `annotated-types` | 0.8.0 | MIT |
| `anyio` | 4.16.0 | MIT |
| `certifi` | 2026.11.20 | MPL-2.0 |
| `cffi` | 2.1.1 | MIT-0 |
| `charset-normalizer` | 3.5.3 | MIT |
| `click` | 8.5.1 | BSD-3-Clause |
| `cryptography` | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| `fastapi` | 0.168.5 | MIT |
| `h11` | 0.16.0 | MIT |
| `httpcore` | 1.0.9 | BSD-3-Clause |
| `httpx` | 0.29.0 | BSD-3-Clause |
| `idna` | 3.22 | BSD-3-Clause |
| `lxml` | 6.2.1 | BSD-3-Clause |
| `numpy` | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| `opentelemetry-api` | 1.46.2 | Apache-2.0 |
| `pdfminer.six` | 20260107 | MIT |
| `pdfplumber` | 0.11.10 | MIT License |
| `pillow` | 13.0.0 | MIT-CMU |
| `pycparser` | 3.12 | BSD-3-Clause |
| `pydantic` | 2.14.4 | MIT |
| `pydantic_core` | 2.50.5 | MIT |
| `pypdf` | 7.4.2 | BSD-3-Clause |
| `pypdfium2` | 5.16.0 | BSD-3-Clause, Apache-2.0, dependency licenses |
| `python-docx` | 1.2.0 | MIT |
| `python-multipart` | 0.0.37 | Apache-2.0 |
| `starlette` | 1.11.2 | BSD-3-Clause |
| `typing-inspection` | 0.4.5 | MIT |
| `typing_extensions` | 4.16.0 | PSF-2.0 |
| `uvicorn` | 0.58.0 | BSD-3-Clause |

## Nur zum Bauen und Prüfen (npm)

| Paket | Version | Lizenz |
|---|---|---|
| `@alloc/quick-lru` | 5.3.0 | MIT |
| `@jridgewell/gen-mapping` | 0.3.13 | MIT |
| `@jridgewell/remapping` | 2.3.5 | MIT |
| `@jridgewell/resolve-uri` | 3.1.2 | MIT |
| `@jridgewell/sourcemap-codec` | 1.6.0 | MIT |
| `@jridgewell/trace-mapping` | 0.3.31 | MIT |
| `@tailwindcss/node` | 4.3.3 | MIT |
| `@tailwindcss/oxide` | 4.3.3 | MIT |
| `@tailwindcss/oxide-*` | 4.3.3 | MIT |
| `@tailwindcss/postcss` | 4.3.3 | MIT |
| `@types/node` | 26.6.5 | MIT |
| `@types/react` | 19.3.0 | MIT |
| `@types/react-dom` | 19.3.0 | MIT |
| `@typescript/typescript-*` | 7.0.2 | Apache-2.0 |
| `csstype` | 3.2.3 | MIT |
| `detect-libc` | 2.1.2 | Apache-2.0 |
| `enhanced-resolve` | 5.26.0 | MIT |
| `graceful-fs` | 4.2.11 | ISC |
| `jiti` | 2.7.0 | MIT |
| `lightningcss` | 1.32.0 | MPL-2.0 |
| `lightningcss-*` | 1.32.0 | MPL-2.0 |
| `magic-string` | 0.30.21 | MIT |
| `tailwindcss` | 4.3.3 | MIT |
| `tapable` | 2.3.3 | MIT |
| `typescript` | 7.0.2 | Apache-2.0 |
| `undici-types` | 8.9.0 | MIT |
