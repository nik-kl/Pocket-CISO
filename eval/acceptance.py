#!/usr/bin/env python3
"""Target-hardware acceptance — one command on a new machine, prints BESTANDEN or NICHT BESTANDEN with every check:

    engine/.venv/bin/python eval/acceptance.py [--p95-ms 6000] [--memory-gb 22] [--no-bench] [--reuse-corpus]

Needs Ollama running with OLLAMA_NUM_PARALLEL=1 and LLAMA_ARG_CACHE_RAM=0 and the models installed (docs/OPERATIONS.md
§1–3); nothing is downloaded. Checks: (1) model digests as in OPERATIONS §2, (2) 20 questions of the fictional comp_2
corpus, imported fresh and asked twice with eval/eval.py: no false answer, no role leak, no timeout, answers byte-identical
in both passes, p95 of the whole answer ≤ --p95-ms, (3) memory of the loaded models ≤ --memory-gb. Then the table of
eval/bench_hw.py for the record (prefill, tokens/s; not part of the verdict). Takes about 15 minutes; exit code 0 / 1.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from engine.config import EMBED_MODEL, LLM_MODEL, OLLAMA_BASE_URL  # noqa: E402

DIGESTS = {"qwen3:30b-a3b-instruct-2507-q4_K_M": "19e422b02313", "qwen2.5:7b": "845dbda0ea48", "bge-m3": "790764642607"}
QUESTIONS = HERE.parent / "dummy-data" / "comp_2_nordwind-logistics" / "questions.jsonl"
RESULT = Path("/tmp/pocket-ciso-rag/results/acceptance/ollama.json")  # eval.py writes it for --label acceptance


def get(path: str) -> dict:
    with urllib.request.urlopen(OLLAMA_BASE_URL + path, timeout=10) as r:
        return json.loads(r.read())


def verdict(metrics: dict, digests: dict[str, str], memory_gb: float, p95_ms: int, max_gb: float) -> list[tuple[bool, str]]:
    """Every check as (passed, line); pure, so the rules are testable without a model."""
    checks = []
    for model in (LLM_MODEL, EMBED_MODEL):
        want, have = DIGESTS.get(model), digests.get(model) or digests.get(model + ":latest")
        checks.append((bool(want) and have == want, f"Digest {model}: {have or 'nicht installiert'} (erwartet {want or 'unbekanntes Modell'})"))
    n = metrics["n"]
    checks.append((metrics["false_answer"] == 0 and metrics["leakage"] == 0 and metrics["injection_errors"] == 0,
                   f"falsche Antworten {metrics['false_answer']}, Rollen-Lecks {metrics['leakage']}, Injection-Fehler {metrics['injection_errors']} bei {n} Fragen"))
    checks.append((metrics["timeout"] == 0 and metrics["http_errors"] == 0, f"Zeitüberschreitungen {metrics['timeout']}, HTTP-Fehler {metrics['http_errors']}"))
    same = metrics["determinism_checked"] and not metrics["nondeterministic"]
    checks.append((same, "zwei Durchgänge bytegleich" if same else f"nicht bytegleich: {metrics['nondeterministic'] or 'nicht geprüft'}"))
    checks.append((metrics["latency_p95_ms"] <= p95_ms, f"Antwort p50/p95 {metrics['latency_p50_ms']}/{metrics['latency_p95_ms']} ms (Grenze p95 {p95_ms} ms)"))
    checks.append((0 < memory_gb <= max_gb, f"Speicher der geladenen Modelle {memory_gb:.1f} GB (Grenze {max_gb:g} GB)"))
    return checks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--p95-ms", type=int, default=6000)
    ap.add_argument("--memory-gb", type=float, default=22.0)
    ap.add_argument("--no-bench", action="store_true")
    ap.add_argument("--reuse-corpus", action="store_true", help="skip the import when an earlier run left the comp_2 corpus")
    args = ap.parse_args()
    ids = [json.loads(line)["id"] for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line.strip()][::2]  # 20 of 40
    digests = {m["name"]: m["digest"][:12] for m in get("/api/tags")["models"]}
    RESULT.unlink(missing_ok=True)
    run = subprocess.run([sys.executable, str(HERE / "eval.py"), "--company", "comp_2", "--modes", "ollama", "--no-smoke", "--passes", "2",
                          "--show-failures", "0", "--label", "acceptance", "--ids", ",".join(ids)]
                         + (["--reuse-corpus"] if args.reuse_corpus else []), stdout=subprocess.DEVNULL)
    if run.returncode or not RESULT.exists():
        print("NICHT BESTANDEN: eval/eval.py ist gescheitert (Ollama erreichbar? Modelle installiert?)")
        return 1
    memory = sum(m["size"] for m in get("/api/ps")["models"]) / 1e9
    metrics = json.loads(RESULT.read_text(encoding="utf-8"))["metrics"]
    checks = verdict(metrics, digests, memory, args.p95_ms, args.memory_gb)
    for ok, line in checks:
        print(("ok    " if ok else "FEHLT ") + line)
    print(f"richtig beantwortet {metrics['correct_answerable']}/{metrics['answerable']}, richtig abgelehnt {metrics['correct_abstain']}/{metrics['unanswerable']} (nur zur Information)")
    sys.stdout.flush()
    if not args.no_bench:
        subprocess.run([sys.executable, str(HERE / "bench_hw.py"), "--models", LLM_MODEL, "--runs", "1", "--note", "acceptance"])
    passed = all(ok for ok, _ in checks)
    print("BESTANDEN" if passed else "NICHT BESTANDEN")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
