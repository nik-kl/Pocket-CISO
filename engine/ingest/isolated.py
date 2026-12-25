"""Reads an uploaded file in a process of its own with a limit on computing time and memory: a file that needs more is
refused, and the engine goes on answering meanwhile."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from ..config import ApiError

CPU_SECONDS = 180
MEMORY_MB = 2048
WAIT_SECONDS = 600  # a busy machine: more time than computing time


def parse_upload(filename: str, data: bytes) -> str:
    """parse_document() with limits. Raises the same ApiErrors, and 413 TOO_COMPLEX when a limit is reached."""
    cmd = [sys.executable, "-m", "engine.ingest", filename, str(CPU_SECONDS), str(MEMORY_MB)]
    try:
        run = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, timeout=WAIT_SECONDS, cwd=Path(__file__).resolve().parents[2])
        reply = json.loads(run.stdout) if run.returncode == 0 else None
    except subprocess.TimeoutExpired:
        reply = None
    if reply is None:
        raise ApiError(413, "TOO_COMPLEX", "Das Dokument ist zu aufwendig zu lesen. Bitte teilen oder vereinfachen.")
    if "error" in reply:
        raise ApiError(*reply["error"])
    return reply["text"]
