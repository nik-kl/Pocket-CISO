"""The Python engine behind staging_sequences.cjs: one JSON line {db, op, args} in, one line {db, out} back."""
import json
import sys
from pathlib import Path

from helpers import rag, token
from engine import inbox
from engine.ingest.chunk import chunk_document, split_document

OPS = {"stage": rag.stage_document, "paste": rag.stage_text, "approve": rag.approve_diff, "decide": rag.decide_replacement, "sync": rag.sync_watched_inbox}
inbox.INBOX_DIR = Path(sys.argv[1])  # the folder of the caller
inbox.parse_upload = lambda _, data: split_document(data.decode("utf-8"))  # in this process: starting one for each file takes most of the time here
(rag.DATA_DIR).mkdir(parents=True, exist_ok=True)
for line in sys.stdin:
    msg = json.loads(line)
    rag.write_db(msg["db"])
    try:
        out = chunk_document(msg["args"]["text"])[1] if msg["op"] == "chunks" else OPS[msg["op"]](token(msg["role"]), **msg["args"])
    except rag.ApiError as e:
        out = {"ok": False, "code": e.code}
    print(json.dumps({"db": rag.read_db(), "out": out}), flush=True)
