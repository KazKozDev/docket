"""Calls in worker processes that can be killed.

OCR engines, PDFium and Saxon are native code: a crash takes the whole process
with it, and a call that hangs cannot be stopped from another thread. The HTTP
server therefore reads documents in processes of its own (`WorkerPool`), and
survives losing one.

A worker is started from scratch, never forked: the server has threads. It is
kept for the next call, so an engine loads its models once. Parent and worker
talk over two pipes. A worker leads its own process group, so killing the
group also ends the Tesseract it was waiting for, and it ends itself when the
pipe from its parent closes. Its temporary files, which hold customers' pages, are
in a folder of its own that is deleted with it.

The model and OCR limits (`docket.limits`) stay with the parent: a worker asks
for a slot over the pipe, so the limits hold across workers and a killed one
cannot keep its slots.
"""
from __future__ import annotations

import os
import pickle
import queue
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from typing import Any, BinaryIO, NoReturn

from . import config, limits
from .logging_setup import configure, get_logger

log = get_logger()

SUPPORTED = sys.platform != "win32"
_SIZE = struct.Struct("!Q")
# A worker can die idle, between two calls. The next call is not to blame.
_STARTS = 3


class WorkerError(RuntimeError):
    """A call that ended without an answer from its worker."""


class WorkerCrashed(WorkerError):
    pass


class WorkerTimeout(WorkerError):
    pass


class WorkersStopped(WorkerError):
    """The pool was closed, usually because the server is stopping."""


class _Gone(Exception):
    """The other end of the pipe closed."""


def _send(stream: BinaryIO, message: tuple) -> None:
    body = pickle.dumps(message)
    try:
        stream.write(_SIZE.pack(len(body)) + body)
        stream.flush()
    except (OSError, ValueError) as exc:
        raise _Gone from exc


def _receive(stream: BinaryIO) -> tuple:
    try:
        size = stream.read(_SIZE.size)
        body = stream.read(_SIZE.unpack(size)[0]) if len(size) == _SIZE.size else b""
    except (OSError, ValueError) as exc:
        raise _Gone from exc
    if not body or len(body) < _SIZE.unpack(size)[0]:
        raise _Gone
    return pickle.loads(body)


# ---- in the worker --------------------------------------------------------------


def _portable(exc: Exception) -> Exception:
    """The exception itself if it survives the trip, else its text."""
    try:
        copy = pickle.loads(pickle.dumps(exc))
    except Exception:  # noqa: BLE001 - whatever its own __reduce__ or __init__ raises
        return RuntimeError(f"{type(exc).__name__}: {exc}")
    return copy if type(copy) is type(exc) else RuntimeError(f"{type(exc).__name__}: {exc}")


def _end_with_parent(temporary: str) -> NoReturn:
    shutil.rmtree(temporary, ignore_errors=True)
    os.killpg(os.getpgrp(), signal.SIGKILL)
    raise SystemExit(1)


def serve(read_fd: int, write_fd: int, temporary: str) -> None:
    """The worker's main loop."""
    inbox: queue.SimpleQueue[tuple] = queue.SimpleQueue()
    requests, replies = os.fdopen(read_fd, "rb"), os.fdopen(write_fd, "wb")
    one_at_a_time = threading.Lock()

    def listen() -> None:
        while True:
            try:
                inbox.put(_receive(requests))
            except _Gone:
                _end_with_parent(temporary)

    @contextmanager
    def slot_from_parent(name: str) -> Iterator[None]:
        with one_at_a_time:
            _send(replies, ("acquire", name))
            inbox.get()
        try:
            yield
        finally:
            _send(replies, ("release", name))

    settings: dict[str, Any] = _receive(requests)[0]
    for name, value in settings.items():
        setattr(config, name, value)
    configure()
    limits.use_slots_of(slot_from_parent)
    threading.Thread(target=listen, daemon=True).start()
    while True:
        function, args = inbox.get()
        _send(replies, ("started",))
        try:
            answer: tuple = ("result", function(*args))
        except Exception as exc:  # noqa: BLE001 - raised again in the parent
            answer = ("error", _portable(exc))
        _send(replies, answer)


# ---- in the parent --------------------------------------------------------------


class _Deadline:
    """Kills the worker when its time is up. Paused while the worker waits for
    a slot: a busy server must not fail the documents that queue."""

    def __init__(self, seconds: float | None, kill: Callable[[], None]) -> None:
        self._left, self._kill = seconds, kill
        self._timer: threading.Timer | None = None
        self._since = 0.0
        self.passed = False

    def _expire(self) -> None:
        self.passed = True
        self._kill()

    def resume(self) -> None:
        if self._left is None:
            return
        self._since = time.monotonic()
        self._timer = threading.Timer(max(self._left, 0.0), self._expire)
        self._timer.daemon = True
        self._timer.start()

    def pause(self) -> None:
        if self._timer is None or self._left is None:
            return
        self._timer.cancel()
        self._timer = None
        self._left -= time.monotonic() - self._since


class _Worker:
    def __init__(self) -> None:
        self._temporary = tempfile.mkdtemp(prefix="docket-worker-")
        their_read, our_write = os.pipe()
        our_read, their_write = os.pipe()
        program = f"import sys; sys.path[:] = {sys.path!r}; from docket.isolation import serve; serve({their_read}, {their_write}, {self._temporary!r})"
        try:
            self._process = subprocess.Popen(
                [sys.executable, "-c", program], stdin=subprocess.DEVNULL,
                pass_fds=(their_read, their_write), start_new_session=True,
                env={**os.environ, "TMPDIR": self._temporary},
            )
        except BaseException:
            os.close(our_write)
            os.close(our_read)
            shutil.rmtree(self._temporary, ignore_errors=True)
            raise
        finally:
            os.close(their_read)
            os.close(their_write)
        self._requests, self._replies = os.fdopen(our_write, "wb"), os.fdopen(our_read, "rb")
        with suppress(_Gone):  # a worker that died already is found out by its first call
            _send(self._requests, ({s.name: getattr(config, s.name) for s in config.SETTINGS},))

    @property
    def pid(self) -> int:
        return self._process.pid

    def kill(self) -> None:
        """End the worker and everything it started."""
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(self._process.pid, signal.SIGKILL)

    def dispose(self) -> int:
        """Kill, clean up and return the exit code. The group is killed before
        the process is reaped, while its id cannot belong to anyone else."""
        self.kill()
        code = self._process.wait()
        for stream in (self._requests, self._replies):
            with suppress(OSError):
                stream.close()
        shutil.rmtree(self._temporary, ignore_errors=True)
        return code

    def call(self, function: Callable, args: tuple, deadline: _Deadline) -> tuple[bool, Any]:
        """(whether it returned, the result or the exception). Raises _Gone if
        the worker died, with `started` telling whether it had begun."""
        self.started = False
        held: list[tuple[str, Any]] = []
        _send(self._requests, (function, args))
        deadline.resume()
        try:
            while True:
                kind, *rest = _receive(self._replies)
                if kind == "started":
                    self.started = True
                elif kind == "acquire":
                    deadline.pause()
                    slot = limits.slot(rest[0])
                    slot.__enter__()
                    held.append((rest[0], slot))
                    deadline.resume()
                    _send(self._requests, ("granted",))
                elif kind == "release":
                    position = max(i for i, (name, _) in enumerate(held) if name == rest[0])
                    held.pop(position)[1].__exit__(None, None, None)
                else:
                    return kind == "result", rest[0]
        finally:
            deadline.pause()
            for _, slot in reversed(held):
                slot.__exit__(None, None, None)


def _ending(code: int) -> str:
    if code >= 0:
        return f"exit code {code}"
    try:
        return signal.Signals(-code).name
    except ValueError:
        return f"signal {-code}"


class WorkerPool:
    """Up to `size` workers, started when first needed and then reused."""

    def __init__(self, size: int) -> None:
        self._free = threading.BoundedSemaphore(size)
        self._lock = threading.Lock()
        self._idle: list[_Worker] = []
        self._all: set[_Worker] = set()
        self._closed = False

    def _take(self) -> _Worker:
        with self._lock:
            if self._closed:
                raise WorkersStopped("the server is stopping")
            worker = self._idle.pop() if self._idle else _Worker()
            self._all.add(worker)
            return worker

    def _discard(self, worker: _Worker) -> int:
        with self._lock:
            self._all.discard(worker)
        return worker.dispose()

    def _give_back(self, worker: _Worker) -> None:
        with self._lock:
            if not self._closed:
                self._idle.append(worker)
                return
        self._discard(worker)

    def call(self, function: Callable[..., Any], *args: Any, timeout: float | None = None) -> Any:
        """`function(*args)` in a worker: a module-level function, arguments
        and result that pickle. What it raises is raised here. A call that
        runs longer than `timeout` seconds, waiting for slots aside, is killed."""
        with self._free:
            for _ in range(_STARTS):
                worker = self._take()
                deadline = _Deadline(timeout, worker.kill)
                try:
                    returned, value = worker.call(function, args, deadline)
                except _Gone:
                    code = self._discard(worker)
                    if self._closed:
                        raise WorkersStopped("the server is stopping") from None
                    if deadline.passed:
                        raise WorkerTimeout(f"stopped after {timeout:g} s") from None
                    if worker.started:
                        raise WorkerCrashed(f"the process reading it died ({_ending(code)})") from None
                    log.warning("a worker process was found dead", extra={"ending": _ending(code)})
                    continue
                except BaseException:
                    self._discard(worker)
                    raise
                self._give_back(worker)
                if returned:
                    return value
                raise value
        raise WorkerCrashed(f"no worker process stays up ({_ending(code)})")

    def close(self) -> None:
        """Kill every worker; calls in progress raise WorkersStopped."""
        with self._lock:
            self._closed = True
            idle, self._idle = self._idle, []
            busy = self._all.difference(idle)
        for worker in busy:
            worker.kill()
        for worker in idle:
            self._discard(worker)


__all__ = [
    "SUPPORTED",
    "WorkerCrashed",
    "WorkerError",
    "WorkerPool",
    "WorkerTimeout",
    "WorkersStopped",
]
