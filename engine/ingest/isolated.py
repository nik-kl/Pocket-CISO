"""Reads an uploaded file in a process of its own with a limit on computing time and memory: a file that needs more is
refused, and the engine goes on answering meanwhile."""
from __future__ import annotations

import json
import signal
import subprocess
import sys
import threading
from pathlib import Path

from ..config import ApiError

CPU_SECONDS = 180
MEMORY_MB = 2048
WAIT_SECONDS = 600  # a busy machine: more time than computing time
SLOT_SECONDS = 30  # a waiting upload holds a thread that queries need too
SLOTS = threading.BoundedSemaphore(2)  # files read at the same time, each with its own MEMORY_MB
FILE_AT_FAULT = {3, -signal.SIGXCPU, -signal.SIGSEGV, -signal.SIGABRT, -signal.SIGBUS}  # 3: memory limit in __main__.py


def parse_upload(filename: str, data: bytes) -> str:
    """parse_document() with limits. Raises the same ApiErrors, 413 TOO_COMPLEX when a limit is reached, and 503 when reading was
    interrupted from outside or no place was free: the inbox tries such a file again."""
    cmd = [sys.executable, "-m", "engine.ingest", f"x{Path(filename).suffix}", str(CPU_SECONDS), str(MEMORY_MB)]
    root = Path(__file__).resolve().parents[2]
    if not SLOTS.acquire(timeout=SLOT_SECONDS):
        raise ApiError(503, "READING_BUSY", "Es werden gerade andere Dokumente gelesen. Bitte später erneut versuchen.")
    try:
        run = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, timeout=WAIT_SECONDS, cwd=root)
    except subprocess.TimeoutExpired:
        raise ApiError(503, "READING_INTERRUPTED", "Das Dokument konnte gerade nicht gelesen werden. Bitte später erneut versuchen.")
    finally:
        SLOTS.release()
    if run.returncode in FILE_AT_FAULT:
        raise ApiError(413, "TOO_COMPLEX", "Das Dokument ist zu aufwendig zu lesen. Bitte teilen oder vereinfachen.")
    if run.returncode != 0:
        raise ApiError(503, "READING_INTERRUPTED", "Das Dokument konnte gerade nicht gelesen werden. Bitte später erneut versuchen.")
    reply = json.loads(run.stdout)
    if "error" in reply:
        raise ApiError(*reply["error"])
    return reply["text"]
