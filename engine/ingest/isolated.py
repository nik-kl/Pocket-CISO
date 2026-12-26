"""Reads an uploaded file and splits it into sections in a process of its own with a limit on computing time and memory: a file that needs more is
refused, and the engine goes on answering meanwhile."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from ..config import ApiError
from .chunk import Split, split_document

CPU_SECONDS = 180
MEMORY_MB = 2048
DIRECT_CHARS = 100_000  # a pasted text up to this length is split in the engine: well under a second
WAIT_SECONDS = 600  # a busy machine: more time than computing time
SLOT_SECONDS = 30  # a waiting upload holds a thread that queries need too
SLOTS = threading.BoundedSemaphore(2)  # files read at the same time, each with its own MEMORY_MB
READERS: set[subprocess.Popen[bytes]] = set()
STOPPING = False  # no threading.Event: its lock would block a signal handler that a second signal interrupts
FILE_AT_FAULT = {3, -signal.SIGXCPU, -signal.SIGSEGV, -signal.SIGABRT, -signal.SIGBUS}  # 3: memory limit in __main__.py


def stop_reading() -> None:
    """The engine is being stopped: it would otherwise wait for the files being read."""
    global STOPPING
    STOPPING = True
    for p in list(READERS):
        p.terminate()


def _read(cmd: list[str], data: bytes) -> tuple[int, bytes]:
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=Path(__file__).resolve().parents[2]) as p:
        READERS.add(p)
        try:
            if STOPPING:
                p.terminate()
            out = p.communicate(data, timeout=WAIT_SECONDS)[0]
        except BaseException:
            p.kill()
            raise
        finally:
            READERS.discard(p)
    return p.returncode, out


def split_text(text: str) -> Split:
    """split_document() for text that is already there, a long one with the limits of an upload."""
    return split_document(text) if len(text) <= DIRECT_CHARS else _in_reader("-", text.encode("utf-8", "surrogatepass"))


def parse_upload(filename: str, data: bytes) -> Split:
    return _in_reader(f"x{Path(filename).suffix}", data)


def _in_reader(name: str, data: bytes) -> Split:
    """parse_document() and split_document() with limits. Raises the same ApiErrors, 413 TOO_COMPLEX when a limit is reached, and 503 when reading was
    interrupted from outside or no place was free: the inbox tries such a file again."""
    cmd = [sys.executable, "-m", "engine.ingest", name, str(CPU_SECONDS), str(MEMORY_MB), str(os.getpid())]
    if not SLOTS.acquire(timeout=SLOT_SECONDS):
        raise ApiError(503, "READING_BUSY", "Es werden gerade andere Dokumente gelesen. Bitte später erneut versuchen.")
    try:
        code, out = _read(cmd, data)
    except subprocess.TimeoutExpired:
        raise ApiError(503, "READING_INTERRUPTED", "Das Dokument konnte gerade nicht gelesen werden. Bitte später erneut versuchen.")
    finally:
        SLOTS.release()
    if code in FILE_AT_FAULT:
        raise ApiError(413, "TOO_COMPLEX", "Das Dokument ist zu aufwendig zu lesen. Bitte teilen oder vereinfachen.")
    if code != 0:
        raise ApiError(503, "READING_INTERRUPTED", "Das Dokument konnte gerade nicht gelesen werden. Bitte später erneut versuchen.")
    reply = json.loads(out)
    if "error" in reply:
        raise ApiError(*reply["error"])
    return Split(*reply["split"])
