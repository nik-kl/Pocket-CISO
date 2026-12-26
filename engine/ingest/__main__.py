"""python -m engine.ingest NAME CPU_SECONDS MEMORY_MB ENGINE_PID: file on stdin (NAME "-": plain text), sections or error as JSON on stdout (started by isolated.py)."""
from __future__ import annotations

import json
import os
import resource
import signal
import sys
import threading
import time

from ..config import ApiError
from .chunk import pieces, split_document
from .parse import parse_document


def _used_mb() -> int:
    """Most memory used so far. Not ru_maxrss on Linux: there a new process starts with the maximum of the engine that started it."""
    if sys.platform == "darwin":
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss >> 20
    with open("/proc/self/status") as f:
        return next(int(ln.split()[1]) for ln in f if ln.startswith("VmHWM")) >> 10


def _limit(cpu_seconds: int, memory_mb: int, engine: int) -> None:
    signal.signal(signal.SIGXCPU, signal.SIG_DFL)  # may be ignored by whoever started the engine
    hard = resource.getrlimit(resource.RLIMIT_CPU)[1]  # may already be lower, and cannot be raised
    soft = cpu_seconds if hard == resource.RLIM_INFINITY else min(cpu_seconds, hard)
    resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))

    def watch() -> None:  # shortcut: checked every 50 ms, so the limit can be passed briefly; use cgroups if that is ever too much
        while _used_mb() < memory_mb and os.getppid() == engine:  # ends with the engine, however that ended
            time.sleep(0.05)
        os._exit(3)

    threading.Thread(target=watch, daemon=True).start()


if __name__ == "__main__":
    reply_to, sys.stdout = sys.stdout, sys.stderr  # whatever a library prints must not end up in the reply
    _limit(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
    try:
        data = sys.stdin.buffer.read()
        scans, struck, crossed, unread, unsure = [], [], [], [], []
        text = data.decode("utf-8", "surrogatepass") if sys.argv[1] == "-" else parse_document(sys.argv[1], data, scans, struck, crossed, unread, unsure)
        answer = {"split": split_document(text)._replace(scans=scans, struck=pieces(struck), crossed=pieces(crossed), unread=unread, unsure=unsure)}
    except ApiError as e:
        answer = {"error": [e.status, e.code, e.error]}
    except MemoryError:  # the machine is short of memory: not the fault of the file
        sys.exit(1)
    except Exception as e:  # noqa: BLE001
        answer = {"error": [422, "UNREADABLE", f"Datei konnte nicht gelesen werden: {type(e).__name__}"]}
    print(json.dumps(answer), file=reply_to, flush=True)
