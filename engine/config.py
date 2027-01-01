"""Configuration from the environment (paths, models, timeouts, thresholds), ApiError and small shared helpers."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path


DATA_DIR = Path(os.getenv("POCKET_CISO_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "pocket-ciso-db.json"
VEC_PATH = DATA_DIR / "vectors.json"
LOCK_DIR = DATA_DIR / ".db.lock"  # cross-process mutex shared with the Node app (atomic mkdir)
AUTH_SECRET_PATH = DATA_DIR / ".auth-secret"
IS_PRODUCTION = os.getenv("NODE_ENV") == "production" or os.getenv("POCKET_CISO_ENV") == "production"
DEMO_MODE = not IS_PRODUCTION and (os.getenv("POCKET_CISO_DEMO") == "1" or os.getenv("POCKET_CISO_DEMO_MODE") == "1")

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
# embeddings may come from another server than the chat model (a chat server that serves no embedding model)
# shortcut: that server speaks LLM_API too; add an EMBED_API switch when chat (OpenAI API) and embeddings (Ollama API) must differ
EMBED_BASE_URL = os.getenv("EMBED_BASE_URL", OLLAMA_BASE_URL).rstrip("/")
# "openai" = any OpenAI-compatible server (LM Studio, vLLM, llama.cpp); OLLAMA_BASE_URL then ends in /v1
LLM_API = os.getenv("LLM_API", "ollama").lower()
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
# answering model: 30B MoE on the target box (Mac Mini 32 GB, 18.7 GB with bge-m3); fallback profile LLM_MODEL=qwen2.5:7b
# (4.8 GB); a model the server does not have is a configuration error (llm.require_models), never replaced by another one
LLM_MODEL = os.getenv("LLM_MODEL", "qwen3:30b-a3b-instruct-2507-q4_K_M")
# staging conflict pairs; may be a larger model than the answering one, falls back to LLM_MODEL
JUDGE_MODEL = os.getenv("JUDGE_MODEL") or LLM_MODEL
EMBED_MODEL = os.getenv("EMBED_MODEL", "bge-m3")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "14"))
LLM_PARALLEL = max(1, int(os.getenv("LLM_PARALLEL", "1")))  # model calls at once; more than 1 only for a server that batches (vLLM)
LLM_QUEUE_WAIT = float(os.getenv("LLM_QUEUE_WAIT", "60"))  # seconds a question waits for the model; read by the gateway too (route.ts)
# chat context and residency: the structured answer prompt stays below 2k tokens (pack ≤ ~1.4k on dev), so 4096 is enough and
# keeps the model far below its 32k default; keep_alive 30m avoids the cold start between queries
LLM_NUM_CTX = int(os.getenv("LLM_NUM_CTX", "4096"))
LLM_KEEP_ALIVE = os.getenv("LLM_KEEP_ALIVE", "30m")
# measurement runs only (eval.py calls the engine in-process): 1 = per answer part the model's raw output, the located
# passages, every finding of the checks and the check call's verdict in the trace; 2 = also ask the check call for parts an
# earlier check had already rejected (one more model call each: latencies of such a run do not count). It copies document
# text into the trace, so the HTTP layer never returns it (api.query drops it for every caller)
ANSWER_DIAG = int(os.getenv("ANSWER_DIAG", "0") or 0)
# candidate N (eval/prereg/N2-fresh-questions.md), off: the check call chooses between two statements, the rejecting one first
CHECK_CHOICE = os.getenv("CHECK_CHOICE", "0") == "1"
EMBED_TIMEOUT = float(os.getenv("EMBED_TIMEOUT", "20"))
CONFLICT_LLM_TIMEOUT = float(os.getenv("CONFLICT_LLM_TIMEOUT", "20"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024
MAX_CHUNK_CHARS = 600
COLLECTION = "policies_live_v1"
INBOX_DIR = Path(os.getenv("WATCHED_INBOX_DIR", DATA_DIR / "inbox"))  # connector folder, gitignored with data/
AUTO_SYNC = os.getenv("AUTO_SYNC", "0") == "1"
AUTO_SYNC_SECONDS = max(5.0, float(os.getenv("AUTO_SYNC_SECONDS", "30")))
CONNECTOR_ACTOR = {"email": "auto-connector@watched_inbox", "role": "L2"}  # clearance used for connector staging + conflict scan
CONNECTOR_AUTHOR = "Auto-Connector (watched_inbox)"
ROLE_RANK = {"L1": 1, "L2": 2, "L3": 3}
GENESIS = "0" * 64
VERSION = "0.6.0"

HASH_ID = "hash-ngram-v1"

# Similarity thresholds per embedding space (cosine). Ollama values follow the product spec; the hash space is calibrated.
PARAMS = {
    "ollama": {
        "conflict_sim": float(os.getenv("CONFLICT_SIM", "0.68")),  # adjusted for bge-m3
        "align": float(os.getenv("ALIGN_SIM", "0.60")),
    },
    "hash": {"conflict_sim": 0.30, "align": 0.35},
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, error: str):
        super().__init__(error)
        self.status, self.code, self.error = status, code, error


def sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def params_for(engine_id: str) -> dict[str, float]:
    return PARAMS["ollama" if engine_id.startswith("ollama:") else "hash"]
