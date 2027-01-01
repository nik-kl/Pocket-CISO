"""Ollama client (chat, embeddings, model detection), hash-n-gram fallback embeddings and the engine label."""
from __future__ import annotations

import httpx
import logging
import math
import numpy as np
import threading
import time
import zlib
from collections import Counter
from typing import Any

from .config import (
    ApiError, EMBED_BASE_URL, EMBED_MODEL, EMBED_TIMEOUT, HASH_ID, JUDGE_MODEL, LLM_API, LLM_API_KEY, LLM_KEEP_ALIVE, LLM_MODEL,
    LLM_NUM_CTX, LLM_TIMEOUT, OLLAMA_BASE_URL,
)

from .model_queue import CHECK, IMPORT, QUESTION, QUEUE
from .search.normalize import content_stems

OPENAI = LLM_API == "openai"
HEADERS = {"Authorization": f"Bearer {LLM_API_KEY}"} if LLM_API_KEY else {}
# not part of the OpenAI API; a server that rejects one gets it dropped (one warning) instead of every call failing (= NEIN)
OPENAI_OPTIONAL = {"reasoning_effort": "none",  # thinking models would spend the 3-token judge budget on reasoning
                   "num_ctx": LLM_NUM_CTX}
TLS = httpx.create_ssl_context()  # shared: httpx builds one per call otherwise, 9 of 12 ms, also for http, and an import makes hundreds of calls
REJECTION_NAMES = {"response_format": ("response_format", "json_schema")}  # how a server's error text may name a parameter
log = logging.getLogger(__name__)


class OllamaClient:
    """Thin httpx wrapper. Every method returns None on failure so callers can degrade."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tags: dict[str, tuple[list[str] | None, float]] = {}  # per server (chat, embeddings): model names, time of the probe
        self._dropped: set[str] = set()  # OPENAI_OPTIONAL parameters the server rejected
        self._digests: dict[str, str] = {}  # Ollama: model name → digest of its weights

    def tags(self, force: bool = False, base: str = OLLAMA_BASE_URL) -> list[str] | None:
        with self._lock:
            names, at = self._tags.get(base, (None, 0.0))
            if not force and time.monotonic() - at < (8.0 if names is not None else 2.0):
                return names
            try:
                if OPENAI:
                    r = httpx.get(f"{base}/models", headers=HEADERS, timeout=2.0, verify=TLS)
                    r.raise_for_status()
                    names = [m["id"] for m in r.json().get("data", [])]
                else:
                    r = httpx.get(f"{base}/api/tags", timeout=2.0, verify=TLS)
                    r.raise_for_status()
                    models = r.json().get("models", [])
                    names = [m["name"] for m in models]
                    self._digests.update({m["name"]: m.get("digest", "") for m in models})
            except Exception:
                names = None
            self._tags[base] = (names, time.monotonic())
            return names

    def mark_down(self, base: str = OLLAMA_BASE_URL) -> None:
        with self._lock:
            self._tags[base] = (None, time.monotonic())

    @staticmethod
    def _match(names: list[str], wanted: str) -> str | None:
        for n in names:
            if n == wanted or n.split(":")[0] == wanted.split(":")[0] and (":" not in wanted or n == wanted):
                return n
        return None

    # The configured model as the server names it, or None (server down or model not installed) — never another installed
    # model: a run that silently answers with a different model looks like a result of the configured one.
    def llm_model(self) -> str | None:
        return self._match(self.tags() or [], LLM_MODEL)

    def judge_model(self) -> str | None:
        return self._match(self.tags() or [], JUDGE_MODEL)

    def embed_model(self) -> str | None:
        return self._match(self.tags(base=EMBED_BASE_URL) or [], EMBED_MODEL)

    def digest(self, model: str) -> str:
        """What identifies the model's weights across restarts: the server's digest (Ollama), else the model name."""
        self.tags()
        return self._digests.get(model) or model

    def missing(self) -> list[str]:
        """Configured models a reachable server does not have (a server that is down is the offline mode, not an error)."""
        chat, emb = self.tags(), self.tags(base=EMBED_BASE_URL)
        wanted = [("LLM_MODEL", LLM_MODEL, chat), ("JUDGE_MODEL", JUDGE_MODEL, chat), ("EMBED_MODEL", EMBED_MODEL, emb)]
        return list(dict.fromkeys(f"{var}={model}" for var, model, names in wanted
                                  if names is not None and not self._match(names, model) and (var != "JUDGE_MODEL" or model != LLM_MODEL)))

    def warm_up(self) -> None:
        """Loads both models, so the first question after a start does not spend its timeout on that. Beside the queue: a question
        asked meanwhile is served as without it. Servers of the OpenAI API have their model loaded."""
        if OPENAI:
            return
        for _ in range(30):  # after a reboot the model server may come up later than the engine: 5 minutes
            if self.tags() is not None:
                break
            time.sleep(10)
        model = self.llm_model()
        if model:
            try:  # no messages = load only; another num_ctx than in _chat_ollama would load the model twice
                httpx.post(f"{OLLAMA_BASE_URL}/api/chat", json={"model": model, "messages": [], "options": {"num_ctx": LLM_NUM_CTX}, "keep_alive": LLM_KEEP_ALIVE},
                           timeout=300, verify=TLS).raise_for_status()
            except httpx.HTTPError as e:
                log.warning("model not loaded at the start: %s", e)
        self.embed(["Start"])  # last: with little free memory, loading the chat model pushes this one out again

    def embed(self, texts: list[str]) -> np.ndarray | None:
        model = self.embed_model()
        if not model or not texts:
            return None
        try:
            out: list[list[float]] = []
            for i in range(0, len(texts), 16):
                batch = texts[i : i + 16]
                if OPENAI:
                    r = httpx.post(f"{EMBED_BASE_URL}/embeddings", headers=HEADERS, json={"model": model, "input": batch}, timeout=EMBED_TIMEOUT, verify=TLS)
                    r.raise_for_status()
                    out.extend(d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"]))
                    continue
                r = httpx.post(f"{EMBED_BASE_URL}/api/embed", json={"model": model, "input": batch}, timeout=EMBED_TIMEOUT, verify=TLS)
                if r.status_code == 404:  # older Ollama: single-prompt endpoint
                    for t in batch:
                        r1 = httpx.post(f"{EMBED_BASE_URL}/api/embeddings", json={"model": model, "prompt": t}, timeout=EMBED_TIMEOUT, verify=TLS)
                        r1.raise_for_status()
                        out.append(r1.json()["embedding"])
                    continue
                r.raise_for_status()
                out.extend(r.json()["embeddings"])
            arr = np.asarray(out, dtype=np.float32)
            if arr.ndim != 2 or arr.shape[0] != len(texts):
                return None
            return arr / np.maximum(np.linalg.norm(arr, axis=1, keepdims=True), 1e-9)
        except Exception:
            self.mark_down(EMBED_BASE_URL)
            return None

    def chat(self, system: str, user: str, *, json_mode: bool = False, schema: dict[str, Any] | None = None, timeout: float = LLM_TIMEOUT,
             max_tokens: int = 256, judge: bool = False) -> str | None:
        """judge=True: staging conflict decisions on JUDGE_MODEL; otherwise LLM_MODEL. schema = Ollama structured output.
        `timeout` starts when it is this call's turn; None also when a question gave up waiting (QUEUE.take_refused)."""
        model = self.judge_model() if judge else self.llm_model()
        if not model:
            return None
        # the only call of a question without a schema is the check of an answer already written (structured.quote_answers)
        with QUEUE.slot(IMPORT if judge else QUESTION if schema else CHECK) as my_turn:
            if not my_turn:
                return None
            if OPENAI:
                return self._chat_openai(model, system, user, timeout, max_tokens, schema)
            return self._chat_ollama(model, system, user, timeout, max_tokens, json_mode, schema)

    def _chat_ollama(self, model: str, system: str, user: str, timeout: float, max_tokens: int, json_mode: bool, schema: dict[str, Any] | None) -> str | None:
        payload: dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.0, "seed": 7, "num_predict": max_tokens, "num_ctx": LLM_NUM_CTX},
            "keep_alive": LLM_KEEP_ALIVE,
        }
        if json_mode or schema:
            payload["format"] = schema or "json"
        if model.startswith("qwen3"):  # thinking model: no reasoning trace (3-token judge budget, latency); other models get no think field
            payload["think"] = False
        try:
            r = httpx.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, timeout=timeout, verify=TLS)
            r.raise_for_status()
            return (r.json().get("message", {}).get("content") or "").strip() or None
        except httpx.ConnectError:
            self.mark_down()
            return None
        except Exception:
            return None  # timeout / bad response: caller falls back to rules, Ollama stays "connected"

    def _chat_openai(self, model: str, system: str, user: str, timeout: float, max_tokens: int, schema: dict[str, Any] | None = None) -> str | None:
        # the structured call sends its JSON schema as response_format; a server that rejects it gets it dropped like the other
        # optional parameters (one warning) — the reply is then unconstrained and the caller parses it (invalid JSON = not_found).
        # json_mode without a schema (staging conflict verdict) stays plain text: servers disagree on json_object
        optional = {**OPENAI_OPTIONAL, **({"response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}} if schema else {})}
        payload = {"model": model, "stream": False, "temperature": 0.0, "seed": 7, "max_tokens": max_tokens,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                   **{k: v for k, v in optional.items() if k not in self._dropped}}
        try:
            while True:
                r = httpx.post(f"{OLLAMA_BASE_URL}/chat/completions", headers=HEADERS, json=payload, timeout=timeout, verify=TLS)
                rejected = [k for k in optional if k in payload and any(n in r.text for n in REJECTION_NAMES.get(k, (k,)))] if r.status_code in (400, 422) else []
                if not rejected:
                    break
                log.warning("LLM server rejected %s; sending without it from now on", ", ".join(rejected))
                self._dropped.update(rejected)
                for k in rejected:
                    payload.pop(k)
            r.raise_for_status()
            return ((r.json().get("choices") or [{}])[0].get("message", {}).get("content") or "").strip() or None
        except httpx.ConnectError:
            self.mark_down()
            return None
        except Exception:
            return None


OLLAMA = OllamaClient()


def require_models() -> None:
    """Queries fail with a configuration error instead of answering without the configured model or with another one."""
    missing = OLLAMA.missing()
    if missing:
        raise ApiError(503, "MODEL_NOT_INSTALLED", f"Konfigurationsfehler: {', '.join(missing)} ist auf dem LLM-Server nicht installiert "
                                                   "(Modellnamen prüfen oder das Modell laden).")

HASH_DIM = 1024


def _bucket(token: str) -> tuple[int, float]:
    h = zlib.crc32(token.encode("utf-8"))
    return h % HASH_DIM, 1.0 if (h >> 16) & 1 else -1.0


def hash_embed(text: str) -> np.ndarray:
    """Deterministic TF + char-4-gram feature hashing (offline space; staging alignment and conflict pre-selection only)."""
    toks = content_stems(text)
    v = np.zeros(HASH_DIM, dtype=np.float32)
    for t, c in Counter(toks).items():
        i, s = _bucket("w:" + t)
        v[i] += s * (1.0 + math.log(c))
        if len(t) >= 5:
            for k in range(len(t) - 3):
                i, s = _bucket("g:" + t[k : k + 4])
                v[i] += s * 0.15
    n = np.linalg.norm(v)
    return v / n if n > 0 else v


class Embedder:
    def engine_id(self) -> str:
        model = OLLAMA.embed_model()
        return f"ollama:{model}" if model else HASH_ID

    def embed(self, texts: list[str], kind: str, engine_id: str) -> np.ndarray | None:
        if not texts:
            return np.zeros((0, HASH_DIM), dtype=np.float32)
        if engine_id == HASH_ID:
            return np.stack([hash_embed(t) for t in texts])
        prefix = ""
        if "nomic" in engine_id:
            prefix = "search_query: " if kind == "query" else "search_document: "
        return OLLAMA.embed([prefix + t for t in texts])


EMBEDDER = Embedder()


def engine_label(engine_id: str | None = None) -> str:
    missing = OLLAMA.missing()
    if missing:
        return f"Konfigurationsfehler: {', '.join(missing)} nicht installiert"
    llm = OLLAMA.llm_model()
    eid = engine_id or EMBEDDER.engine_id()
    emb = eid.split(":", 1)[1] if eid.startswith("ollama:") else "Hash-Ngram"
    if llm:
        judge = OLLAMA.judge_model()
        return f"{'OpenAI-API' if OPENAI else 'Ollama'} {llm}" + (f" (Judge {judge})" if judge and judge != llm else "") + f" + {emb}"
    return f"Rule-based + {emb}" + (" (Ollama offline)" if OLLAMA.tags() is None else "")
