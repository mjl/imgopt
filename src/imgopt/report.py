# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Warnings, results, progress lines and the final summary."""

import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

# Warnings go to this logger (the command line prints them to stderr) and to
# the collecting list of the file being processed, if any
log = logging.getLogger("imgopt")
log.addHandler(logging.NullHandler())
_collected: ContextVar[list[str] | None] = ContextVar("imgopt_warnings", default=None)
# What the file being processed in this thread is up to, for the status line
_on_step: ContextVar[Callable[[str], None] | None] = ContextVar("imgopt_step", default=None)


def warn(msg: str) -> None:
    if (collected := _collected.get()) is not None:
        collected.append(msg)
    log.warning(msg)


@contextmanager
def collect() -> Iterator[list[str]]:
    """Collect the warnings issued in this thread inside the with block."""
    warnings: list[str] = []
    token = _collected.set(warnings)
    try:
        yield warnings
    finally:
        _collected.reset(token)


def step(what: str) -> None:
    """Tell the status line what the current file is up to, e.g. "trying avif"."""
    if (on_step := _on_step.get()) is not None:
        on_step(what)


@contextmanager
def steps(on_step: Callable[[str], None] | None) -> Iterator[None]:
    """Send the steps reported in this thread inside the with block to ON_STEP."""
    token = _on_step.set(on_step)
    try:
        yield
    finally:
        _on_step.reset(token)


class Status:
    """A line at the bottom of the terminal STREAM naming the files in
    progress and their current step; does nothing if STREAM is None. Other
    output to the terminal goes inside suspended()."""

    def __init__(self, stream: TextIO | None):
        self.stream = stream
        self.active: dict[str, str] = {}
        self.lock = threading.RLock()
        self.shown = False

    def update(self, name: str, what: str | None) -> None:
        """NAME is now at step WHAT; None: it is finished."""
        if self.stream is None:
            return
        with self.lock:
            if what is None:
                self.active.pop(name, None)
            else:
                self.active[name] = what
            self._clear()
            self._draw()

    @contextmanager
    def suspended(self) -> Iterator[None]:
        with self.lock:
            self._clear()
            try:
                yield
            finally:
                self._draw()

    def close(self) -> None:
        with self.lock:
            self._clear()
            self.active.clear()

    def _clear(self) -> None:
        if self.shown and self.stream:
            self.stream.write("\r\033[K")
            self.stream.flush()
            self.shown = False

    def _draw(self) -> None:
        if not self.active or not self.stream:
            return
        try:
            width = os.get_terminal_size(self.stream.fileno()).columns or 80   # 0: unknown
        except (OSError, ValueError):
            width = 80
        line = "  ".join(f"{os.path.basename(n)}: {w}" for n, w in self.active.items())
        if len(line) >= width:
            line = line[:width - 2] + "…"
        self.stream.write(f"\033[2m{line}\033[0m")
        self.stream.flush()
        self.shown = True


def saving(before: int, after: int) -> float:
    """Percent saved going from BEFORE to AFTER bytes; 0 if BEFORE is 0."""
    return (before - after) * 100 / before if before else 0.0


def pct(before: int, after: int) -> str:
    return f"{saving(before, after):.1f}"


def display(path: str) -> str:
    return path.removeprefix("./")


def tilde(path: Path) -> str:
    """PATH with the home folder as ~."""
    home = os.path.expanduser("~")
    s = str(path)
    return "~" + s.removeprefix(home) if s == home or s.startswith(home + os.sep) else s


@dataclass
class Result:
    """What happened to one file (in a dry run: what would have)."""

    path: str
    """The file."""
    before: int
    """Its size before."""
    after: int
    """The size of its smallest version: the file, or the converted copy."""
    note: str = ""
    """What the command line shows after the name."""
    kept: int = 0
    """The size of an original left next to its converted copy."""
    ok: bool = True
    """False if something couldn't be written; see warnings."""
    converted: str | None = None
    """best: the converted copy that won, next to the original."""
    copies: list[str] = field(default_factory=list)
    """also: the extra copies written."""
    warnings: list[str] = field(default_factory=list)
    """Warnings while processing it."""

    @property
    def saved(self) -> int:
        """Bytes saved: before - after."""
        return self.before - self.after


class Summary:
    """Prints a line per finished file, prefixed with a [done/total] counter
    if PROGRESS, and the totals at the end."""

    def __init__(self, dry_run: bool, total: int = 0, progress: bool = False, status: Status | None = None):
        self.dry_run = dry_run
        self.total = total
        self.progress = progress
        self.status = status or Status(None)
        self.done = self.files = self.before = self.after = self.kept = self.nkept = 0

    def complete(self, r: Result | None) -> None:
        """A file is finished; R is None if it was skipped."""
        self.done += 1
        if r:
            self.add(r)

    def add(self, r: Result) -> None:
        self.files += 1
        self.before += r.before
        self.after += r.after
        if r.kept:
            self.kept += r.kept
            self.nkept += 1
        name = display(r.path) + (f"  {r.note}" if r.note else "")
        if r.after < r.before:
            line = f"{pct(r.before, r.after):>6}%  {r.before:8d} -> {r.after:8d}  {name}"
        else:
            line = f"    --   {r.before:8d}             {name}"
        if self.progress:
            line = f"[{self.done:{len(str(self.total))}d}/{self.total}] {line}"
        with self.status.suspended():
            print(line, flush=True)

    def finish(self) -> None:
        if not self.files:
            print("no images found")
            return
        saved = self.before - self.after
        share = saving(self.before, self.after)
        verb = "would save" if self.dry_run else "saved"
        print(f"\n{self.files} files, {self.before} -> {self.after} bytes, {verb} {saved} bytes ({share:.1f}%)")
        if self.nkept:
            are = "would be" if self.dry_run else "are"
            print(f"{self.nkept} originals ({self.kept} bytes) {are} kept next to their converted copies; "
                  "--replace moves them to the Trash")
