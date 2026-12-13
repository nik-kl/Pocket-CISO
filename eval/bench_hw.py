"""Hardware benchmark for the answering call — run it on a machine before it carries the engine (e.g. the Mac Mini):

  engine/.venv/bin/python eval/bench_hw.py [--models qwen3:30b-a3b-instruct-2507-q4_K_M,qwen2.5:7b] [--tokens 1430,1605]
                                           [--runs 3] [--note "MacBook, on battery"]

Sends the engine's structured call (same system prompt, JSON schema and options) with an invented evidence pack of a
typical length (default: p50 and p95 prompt tokens of the dev runs) and prints one table row per model and length:
prefill time, generation time, tokens/s, the memory the loaded model takes (as `ollama ps` shows it) and the macOS GPU
memory limit (sysctl iogpu.wired_limit_mb; 0 = system default). A short other call runs before every timed one, as the
engine's check call does in operation: the prefill time is that of the whole prompt unless the server restores it from
its own cache. Needs the models installed; nothing is downloaded.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.answer.structured import SCHEMA, SYSTEM  # noqa: E402
from engine.config import LLM_MODEL, LLM_NUM_CTX, OLLAMA_BASE_URL  # noqa: E402

# invented policy sentences (no corpus text): the pack is filled with them up to the wanted prompt length
SENTENCES = [
    "Besucher melden sich am Empfang an und erhalten einen Tagesausweis.",
    "Besucherlisten werden 90 Tage aufbewahrt und danach gelöscht.",
    "Der Zutritt zum Serverraum ist nur in Begleitung des IT-Betriebs gestattet.",
    "Leihgeräte sind spätestens nach 14 Tagen an den IT-Service zurückzugeben.",
    "Passwörter für Dienstkonten werden alle 180 Tage gewechselt.",
    "Der Verlust eines Dienstgeräts ist innerhalb von 4 Stunden dem Service Desk zu melden.",
    "Backups der Dateiserver werden täglich erstellt und 35 Tage vorgehalten.",
    "Änderungen an der Firewall genehmigt die IT-Leitung im wöchentlichen Change Board.",
    "External partners receive access only after a signed confidentiality agreement.",
    "Restore tests are carried out every quarter and documented in the operations log.",
    "Wartungsarbeiten an der Klimaanlage finden nur im vereinbarten Wartungsfenster statt.",
    "Notfallübungen werden einmal jährlich mit allen Standortleitungen durchgeführt.",
]
QUESTION = "Wie lange werden Besucherlisten aufbewahrt und wer genehmigt Änderungen an der Firewall?"


def pack(sentences: int, shift: int) -> str:
    """Numbered spans of three sentences each, as the engine shows them; `shift` rotates the text so that no two runs share
    a prompt beyond the system prompt."""
    s = [SENTENCES[(shift + n) % len(SENTENCES)] for n in range(sentences)]
    return "\n\n".join(f"[S{k // 3 + 1}] Handbuch {shift + k // 3} › Abschnitt {k // 3 + 1}\n{' '.join(s[k:k + 3])}" for k in range(0, len(s), 3))


def post(path: str, body: dict[str, Any], timeout: float = 600.0) -> dict[str, Any]:
    req = urllib.request.Request(OLLAMA_BASE_URL + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def call(model: str, sentences: int, shift: int, predict: int = 900) -> dict[str, Any]:
    body = {"model": model, "stream": False, "format": SCHEMA, "keep_alive": "5m",
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": f"Frage: {QUESTION}\n\nTextstellen:\n{pack(sentences, shift)}"}],
            "options": {"temperature": 0.0, "seed": 7, "num_predict": predict, "num_ctx": LLM_NUM_CTX}}
    if model.startswith("qwen3"):
        body["think"] = False
    return post("/api/chat", body)


def sentences_for(model: str, tokens: int) -> int:
    """Number of pack sentences that gives about `tokens` prompt tokens with this model's tokenizer: two one-token probes
    give the fixed part (system prompt, question) and the tokens per sentence."""
    n1, n2 = max(3, tokens // 40), max(6, tokens // 20)
    t1, t2 = (call(model, n, 900 + n, predict=1).get("prompt_eval_count") or 0 for n in (n1, n2))
    return max(3, round(n1 + (tokens - t1) * (n2 - n1) / (t2 - t1))) if t2 > t1 else n2


def sh(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def bench(model: str, tokens: int, runs: int) -> dict[str, Any]:
    n = sentences_for(model, tokens)
    got = []
    for shift in range(1, runs + 1):
        post("/api/chat", {"model": model, "stream": False, "messages": [{"role": "user", "content": "ok"}], "options": {"num_predict": 1, "num_ctx": LLM_NUM_CTX},
                           **({"think": False} if model.startswith("qwen3") else {})})
        got.append(call(model, n, shift))
    med = lambda key: statistics.median(g.get(key) or 0 for g in got)  # noqa: E731
    with urllib.request.urlopen(OLLAMA_BASE_URL + "/api/ps", timeout=10) as r:
        loaded = next((m for m in json.loads(r.read()).get("models", []) if m.get("name") == model), {})
    return {"model": model, "prompt_tokens": round(med("prompt_eval_count")), "prefill_ms": round(med("prompt_eval_duration") / 1e6),
            "output_tokens": round(med("eval_count")), "generation_ms": round(med("eval_duration") / 1e6),
            "tokens_per_s": round(med("eval_count") / (med("eval_duration") / 1e9), 1) if med("eval_duration") else 0.0,
            "loaded_gb": round((loaded.get("size") or 0) / 1e9, 1), "gpu_gb": round((loaded.get("size_vram") or 0) / 1e9, 1)}


def table(rows: list[dict[str, Any]], note: str) -> str:
    mem = sh(["sysctl", "-n", "hw.memsize"])
    head = (f"Hardware: {sh(['sysctl', '-n', 'machdep.cpu.brand_string']) or 'unknown'}, {int(mem) // 2**30 if mem.isdigit() else '?'} GB · "
            f"GPU memory limit iogpu.wired_limit_mb = {sh(['sysctl', '-n', 'iogpu.wired_limit_mb']) or 'n/a'} (0 = system default) · "
            f"num_ctx {LLM_NUM_CTX} · server {OLLAMA_BASE_URL}{' · ' + note if note else ''}\n\n")
    out = "| model | prompt tokens | prefill ms | output tokens | generation ms | tokens/s | loaded GB (GPU GB) |\n|---|---|---|---|---|---|---|\n"
    for r in rows:
        out += (f"| {r['model']} | {r['prompt_tokens']} | {r['prefill_ms']} | {r['output_tokens']} | {r['generation_ms']} | {r['tokens_per_s']} | "
                f"{r['loaded_gb']} ({r['gpu_gb']}) |\n")
    return head + out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default=f"{LLM_MODEL},qwen2.5:7b")
    ap.add_argument("--tokens", default="1430,1605", help="prompt lengths: p50 and p95 of the dev runs (comp_1, 30B)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--note", default="")
    args = ap.parse_args()
    rows = []
    for model in [m for m in args.models.split(",") if m]:
        call(model, 3, 900, predict=1)  # load the model; not timed
        rows += [bench(model, int(t), args.runs) for t in args.tokens.split(",")]
        post("/api/generate", {"model": model, "keep_alive": 0})  # unload: the next model's memory figure stands alone
    print(table(rows, args.note))


if __name__ == "__main__":
    main()
