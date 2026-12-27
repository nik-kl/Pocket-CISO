"""Evidence pack (v2): the numbered spans [S1..Sn] one structured LLM call answers from — role view only, no instruction spans."""
from __future__ import annotations

from dataclasses import dataclass

from .gate import Part
from .. import config
from ..search.lexical import coverage, doc_title, section_title
from ..search.normalize import INSTRUCTION_RE, TABLE_LABEL, fold

PACK_SPANS = 8
PACK_TOKENS = 2500
SECTION_SPANS = 6  # SECTION_SEARCH: whole chunks; 6 of them are as long as the 8 excerpts at the 95th percentile


@dataclass
class Entry:
    chunk: int
    lo: int  # first and last sentence of the chunk shown (anchor ± one neighbour)
    hi: int


def _anchors(idx: "LexIndex", part: Part, share: int = 0) -> list[tuple[int, int]]:
    """Spans of one part by priority: its selected windows (answering span first), then per further ranked chunk the span
    with the highest key-term coverage."""
    out = [s for w in part.windows for s in reversed(w)]
    ranked = part.ranked
    if config.SECTION_SEARCH and part.lead:
        # the ranking's order, but what opened the door is always among the chunks the model reads
        judged = list(dict.fromkeys(i for i, _ in out))
        top = ranked[: max(share, len(judged))]
        top = top[: len(top) - len([i for i in judged if i not in top])]
        ranked = top + [i for i in judged if i not in top] + [i for i in ranked[: part.lead] if i not in top]
        out = []
    for i in ranked:
        ok = [k for k in range(len(idx.span_text[i])) if not idx.span_instr[i][k]]
        if ok:
            out.append((i, max(ok, key=lambda k: (coverage(part.qt, idx.span_terms[i][k], idx.ctx_terms[i]), -k))))
    return out


def entry_sentences(idx: "LexIndex", e: Entry) -> list[str]:
    return [TABLE_LABEL.sub("", idx.span_text[e.chunk][k]) for k in range(e.lo, e.hi + 1)]


def entry_text(idx: "LexIndex", e: Entry) -> str:
    return " ".join(entry_sentences(idx, e))


def entry_path(idx: "LexIndex", e: Entry) -> str:
    c = idx.chunks[e.chunk]
    if c["section"] in (c.get("instr") or ()) or INSTRUCTION_RE.search(fold(c["section"])):  # a heading aimed at the AI stays out
        return doc_title(c["docName"])
    return f"{doc_title(c['docName'])} › {section_title(c['section'])}"


def _tokens(text: str) -> int:
    return len(text) // 3  # shortcut: chars/3 ≈ Qwen tokens for German prose, switch to the model tokenizer if the cap ever binds


def evidence_pack(idx: "LexIndex", parts: list[Part], max_spans: int = PACK_SPANS, max_tokens: int = PACK_TOKENS) -> list[Entry]:
    """Anchors of all parts interleaved (deterministic: part order, then priority); each anchor comes with the previous and
    the next sentence of its chunk (a table row alone: rows are self-contained and carry their column labels); anchors that
    touch an entry of the same chunk extend it; at most `max_spans` entries and about `max_tokens` tokens."""
    if config.SECTION_SEARCH:  # chunks in the order of the ranking, each as a whole
        max_spans = min(max_spans, SECTION_SPANS)
    lists = [_anchors(idx, p, max_spans // max(1, sum(bool(x.ranked) for x in parts))) for p in parts]
    pack: list[Entry] = []
    used = 0
    for n in range(max((len(a) for a in lists), default=0)):
        for anchors in lists:
            if n >= len(anchors):
                continue
            i, k = anchors[n]
            if idx.span_instr[i][k]:
                continue  # flagged sentences never enter the pack, neither as anchor nor as neighbour
            spans = idx.span_text[i]
            lo, hi = k, k
            if config.SECTION_SEARCH:
                while lo > 0 and not idx.span_instr[i][lo - 1]:
                    lo -= 1
                while hi + 1 < len(spans) and not idx.span_instr[i][hi + 1]:
                    hi += 1
            elif not TABLE_LABEL.match(spans[k]):
                lo = k - 1 if k > 0 and not idx.span_instr[i][k - 1] and not TABLE_LABEL.match(spans[k - 1]) else k
                hi = k + 1 if k + 1 < len(spans) and not idx.span_instr[i][k + 1] and not TABLE_LABEL.match(spans[k + 1]) else k
            near = next((e for e in pack if e.chunk == i and e.lo - 1 <= hi and lo <= e.hi + 1), None)
            if near:
                before = _tokens(entry_text(idx, near))
                near.lo, near.hi = min(near.lo, lo), max(near.hi, hi)
                used += _tokens(entry_text(idx, near)) - before
                continue
            e = Entry(i, lo, hi)
            cost = _tokens(entry_path(idx, e) + entry_text(idx, e))
            if len(pack) >= max_spans or used + cost > max_tokens:
                return pack
            pack.append(e)
            used += cost
    return pack


def pack_prompt(idx: "LexIndex", pack: list[Entry]) -> str:
    return "\n\n".join(f"[S{n + 1}] {entry_path(idx, e)}\n{entry_text(idx, e)}" for n, e in enumerate(pack))
