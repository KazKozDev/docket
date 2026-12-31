"""Functions the isolation tests run in worker processes, which import them
by name."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

from docket import config, limits


def add(a, b):
    return a + b


def pid():
    return os.getpid()


def text_model():
    return config.TEXT_MODEL


def crash():
    os.abort()


def hang(marker: str):
    """Waits for a child process, as pytesseract does."""
    child = subprocess.Popen(["sleep", "300"])
    Path(marker).write_text(f"{os.getpid()} {child.pid}")
    child.wait()


def refuse():
    raise ValueError("no such page")


class Unpicklable(Exception):
    def __init__(self, first, second):
        super().__init__(f"{first} {second}")
        self.lock = threading.Lock()


def refuse_oddly():
    raise Unpicklable("odd", "failure")


def hold_slot(name: str, seconds: float, *, marker: str | None = None):
    with limits.slot(name):
        if marker:
            Path(marker).write_text("held")
        time.sleep(seconds)
    return time.time()


def crash_holding(name: str):
    with limits.slot(name):
        os.abort()
