"""The Python engine behind staging_sequences.cjs: one JSON line {db, op, args} in, one line {db, out} back."""
import json
import sys
from pathlib import Path

from helpers import rag, token
from engine import inbox

OPS = {"stage": rag.stage_document, "paste": rag.stage_text, "approve": rag.approve_diff, "decide": rag.decide_replacement, "sync": rag.sync_watched_inbox}
inbox.INBOX_DIR = Path(sys.argv[1])  # the folder of the Node engine: both read the same files
(rag.DATA_DIR).mkdir(parents=True, exist_ok=True)
for line in sys.stdin:
    msg = json.loads(line)
    rag.write_db(msg["db"])
    try:
        out = OPS[msg["op"]](token(msg["role"]), **msg["args"])
    except rag.ApiError as e:
        out = {"ok": False, "code": e.code}
    print(json.dumps({"db": rag.read_db(), "out": out}), flush=True)
