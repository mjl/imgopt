"""Warnings, results, progress lines and the final summary."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

# Warnings go to this logger (the command line prints them to stderr) and to
# the collecting list of the file being processed, if any
log = logging.getLogger("imgopt")
log.addHandler(logging.NullHandler())
_collected: ContextVar[list[str] | None] = ContextVar("imgopt_warnings", default=None)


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


def pct(before: int, after: int) -> str:
    return f"{(before - after) * 100 / before:.1f}"


def display(path: str) -> str:
    return path.removeprefix("./")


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

    def __init__(self, dry_run: bool, total: int = 0, progress: bool = False):
        self.dry_run = dry_run
        self.total = total
        self.progress = progress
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
        print(line, flush=True)

    def finish(self) -> None:
        if not self.files:
            print("no images found")
            return
        saved = self.before - self.after
        share = saved * 100 / self.before if self.before else 0
        verb = "would save" if self.dry_run else "saved"
        print(f"\n{self.files} files, {self.before} -> {self.after} bytes, {verb} {saved} bytes ({share:.1f}%)")
        if self.nkept:
            are = "would be" if self.dry_run else "are"
            print(f"{self.nkept} originals ({self.kept} bytes) {are} kept next to their converted copies; "
                  "--replace moves them to the Trash")
