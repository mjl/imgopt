# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Finding and running the external image tools."""

import contextlib
import functools
import os
import shutil
import signal
import threading
from collections.abc import Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import TypeAlias

from imgopt.report import warn

# MacPorts' then Homebrew's (Apple silicon, Intel) directories, searched
# before PATH: apps and droplets started from Finder don't get the shell's PATH
EXTRA_PATH: tuple[str, ...] = ("/opt/local/bin", "/opt/local/sbin", "/opt/homebrew/bin", "/usr/local/bin")

Arg: TypeAlias = str | int | Path   # a tool's command-line argument


class Cancelled(Exception):
    """run() was stopped: its Cancel is set."""


class Cancel(threading.Event):
    """An Event that, when set, also stops the tools running for it at once
    (SIGTERM), instead of letting them finish: what they write is only ever a
    temporary file. A run() under cancelled_by(it) then raises Cancelled.
    The command line doesn't need this: Ctrl-C reaches the tools itself."""

    def set(self) -> None:
        super().set()
        with _lock:
            for pid, cancel in _running.items():
                if cancel is self:
                    _kill(pid)


_cancel: ContextVar[threading.Event | None] = ContextVar("imgopt_cancel", default=None)
_running: dict[int, threading.Event] = {}   # tool processes, by the Event that stops them
_lock = threading.Lock()


@contextlib.contextmanager
def cancelled_by(cancel: threading.Event | None) -> Iterator[None]:
    """Let CANCEL stop the tools run in this thread inside the with block:
    run() raises Cancelled once it is set, and a Cancel also terminates them."""
    token = _cancel.set(cancel)
    try:
        yield
    finally:
        _cancel.reset(token)


def _kill(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)


def search_path() -> str:
    return os.pathsep.join([*EXTRA_PATH, os.environ.get("PATH", "")])


@functools.cache
def which(name: str) -> str | None:
    return shutil.which(name, path=search_path())


def have(name: str) -> bool:
    return which(name) is not None


def warn_missing() -> None:
    """Warn about missing tools that a whole format depends on."""
    for tool, kind in (("oxipng", "PNG"), ("gifsicle", "GIF"), ("svgo", "SVG")):
        if not have(tool):
            warn(f"{tool} not found, {kind} files will be skipped (run: imgopt --install-tools)")


def run(name: str, *args: Arg, stdout: Path | None = None) -> bool:
    """Run tool NAME quietly (output to STDOUT if given). True if it exists and
    exited 0. Raises Cancelled when stopped (see cancelled_by)."""
    cancel = _cancel.get()
    if cancel is not None and cancel.is_set():
        raise Cancelled
    exe = which(name)
    if exe is None:
        return False
    cmd = [exe, *map(_arg, args)]
    env = {**os.environ, "PATH": search_path()}   # e.g. svgo needs node
    out = (str(stdout), os.O_WRONLY | os.O_CREAT | os.O_TRUNC) if stdout else (os.devnull, os.O_WRONLY)
    # posix_spawn, not fork + exec (subprocess): tools run from worker threads
    # while others work, and fork runs other libraries' fork handlers, which
    # can deadlock with another thread (OpenBLAS' did, scoring for -Q). The
    # child opens its stdin/stdout/stderr itself; SIGPIPE and SIGXFSZ, which
    # Python ignores and a child would inherit, go back to their defaults as
    # subprocess does.
    actions = [(os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
               (os.POSIX_SPAWN_OPEN, 1, *out, 0o666),
               (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0)]
    try:
        pid = os.posix_spawn(exe, cmd, env, file_actions=actions, setsigdef=(signal.SIGPIPE, signal.SIGXFSZ))
    except OSError:
        return False
    if cancel is None:
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    with _lock:
        _running[pid] = cancel
        if cancel.is_set():   # set before the process was registered
            _kill(pid)
    # Wait without reaping, unregister, then reap: Cancel.set() must not kill
    # a pid that was reaped and reused by another process meanwhile.
    # os.waitid is missing on macOS before Python 3.13; there we reap first,
    # then unregister. That leaves a race: between waitpid() returning and
    # the del below, the pid is free, and if the OS reused it for an
    # unrelated process and Cancel.set() ran in that window, the unrelated
    # process would get SIGTERM. macOS hands out pids sequentially, so reuse
    # within microseconds would need a full pid wraparound: will not happen
    # in real life, risk accepted.
    if hasattr(os, "waitid"):
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
        with _lock:
            del _running[pid]
        status = os.waitpid(pid, 0)[1]
    else:
        status = os.waitpid(pid, 0)[1]
        with _lock:
            del _running[pid]
    if cancel.is_set():
        raise Cancelled
    return os.waitstatus_to_exitcode(status) == 0


def _arg(a: Arg) -> str:
    # a path like "-foo.png" would be read as an option
    if isinstance(a, Path) and str(a).startswith("-"):
        return f"./{a}"
    return str(a)
