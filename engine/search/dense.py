"""Dense retrieval (bge-m3 via Ollama), reciprocal-rank fusion and document-diversified candidates."""
from __future__ import annotations

import re
import numpy as np
from collections import Counter, defaultdict
from typing import Any

from ..config import ROLE_RANK
from ..llm import EMBEDDER, OLLAMA
from .lexical import BM25_K1, RRF_K, RoleView, chunk_order_key, doc_title, section_title
from ..store import _DB_CACHE, ensure_vectors, window_key


_QVEC_CACHE: dict[tuple[str, str], np.ndarray] = {}


def reset_query_caches() -> None:
    _QVEC_CACHE.clear()
    _DB_CACHE.update(key=None, db=None)


def query_vectors(texts: list[str], eid: str) -> np.ndarray | None:
    missing = [t for t in texts if (eid, t) not in _QVEC_CACHE]
    if missing:
        arr = EMBEDDER.embed(missing, "query", eid)
        if arr is None:
            return None
        for t, v in zip(missing, arr):
            if len(_QVEC_CACHE) > 2000:
                _QVEC_CACHE.clear()
            _QVEC_CACHE[(eid, t)] = v
    return np.stack([_QVEC_CACHE[(eid, t)] for t in texts])


def dense_scores(db: dict[str, Any], view: RoleView, texts: list[str]) -> dict[int, float] | None:
    """Cosine of each allowed chunk (max over the query texts); None when no Ollama embedding model is available."""
    if not OLLAMA.embed_model():
        return None
    eid, vecs = ensure_vectors(db, staged=False)
    if not eid.startswith("ollama:"):
        return None
    qm = query_vectors(texts, eid)
    if qm is None:
        return None
    out: dict[int, float] = {}
    for i in view.allowed:
        v = vecs.get(view.idx.chunks[i]["id"])
        if v is not None:
            out[i] = float(np.max(qm @ v))
    return out


_WINDOWS: tuple[list[dict[str, Any]], dict[str, tuple[str, str]]] | None = None


def section_windows(chunks: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """Chunk id → (vector key, text) of its window: the title path, the previous chunk of the section, the chunk, the next one. A neighbour above the chunk's
    own clearance stays out: its words must not steer what a lower role finds."""
    global _WINDOWS
    if _WINDOWS is not None and _WINDOWS[0] is chunks:  # the list of the cached database: built once per corpus, not per question
        return _WINDOWS[1]
    sections: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for c in sorted(chunks, key=chunk_order_key):
        part = re.search(r" *\(Teil (\d+)\)$", c["section"])
        sections[c["docName"], c["section"][: part.start()] if part else c["section"]].append((int(part[1]) if part else 1, c))
    out: dict[str, tuple[str, str]] = {}
    for rows in sections.values():
        seq = [c for _, c in sorted(rows, key=lambda r: r[0])]
        for n, c in enumerate(seq):
            near = [x["content"] for x in seq[max(0, n - 1) : n + 2] if ROLE_RANK[x["minRole"]] <= ROLE_RANK[c["minRole"]]]
            text = f"{doc_title(c['docName'])} › {section_title(c['section'])}\n" + " ".join(near)
            out[c["id"]] = (window_key(text), text)
    _WINDOWS = (chunks, out)
    return out


def section_ranking(db: dict[str, Any], view: RoleView, text: str, weights: dict[str, float], bm: dict[int, float], dense: dict[int, float]) -> list[int]:
    """Order for the passages shown: 0.7 × meaning (mean cosine of the chunk and of its window, stretched to 0..1) + 0.3 × words. The word
    score is a share of what a full match would score, so the best of only weak word hits no longer counts as a full one."""
    eid, vecs = ensure_vectors(db, staged=False)
    windows = section_windows(db["live_chunks"])
    qv = query_vectors([text], eid) if eid.startswith("ollama:") else None
    ids = [i for i in view.allowed if i in dense]
    if qv is None or not ids:
        return fuse(view, bm, dense)
    win = [vecs.get(windows[view.idx.chunks[i]["id"]][0]) for i in ids]
    mean = np.array([(dense[i] + float(qv[0] @ w)) / 2 if w is not None else dense[i] for i, w in zip(ids, win)])
    mean = (mean - mean.min()) / max(float(mean.max() - mean.min()), 1e-9)
    full = sum(w * view.idf(t) for t, w in weights.items()) * (BM25_K1 + 1)
    score = {i: 0.7 * float(m) + 0.3 * bm.get(i, 0.0) / max(full, 1e-9) for i, m in zip(ids, mean)}
    return sorted(ids, key=lambda i: (-score[i], i))


def fuse(view: RoleView, *scores: dict[int, float] | None) -> list[int]:
    """Reciprocal rank fusion (k = 60); ties broken by the stable chunk order (index position), never by the chunk id."""
    fused: dict[int, float] = defaultdict(float)
    for sc in scores:
        if not sc:
            continue
        ranking = sorted((i for i in sc if sc[i] > 0), key=lambda i: (-sc[i], i))
        for r, i in enumerate(ranking):
            fused[i] += 1.0 / (RRF_K + r + 1)
    return sorted(fused, key=lambda i: (-fused[i], i))


CAND_K, CAND_PER_DOC = 12, 3


def diversify(idx: "LexIndex", fused: list[int], k: int = CAND_K, per_doc: int = CAND_PER_DOC) -> list[int]:
    """Candidates diversified by document (class 5): fused order, at most `per_doc` chunks per document, `k` in total, so a
    large document on the topic cannot push other documents (and their contradicting values) out of the candidate list."""
    out: list[int] = []
    n: Counter[str] = Counter()
    for i in fused:
        d = idx.chunks[i]["docName"]
        if n[d] < per_doc:
            out.append(i)
            n[d] += 1
            if len(out) >= k:
                break
    return out
