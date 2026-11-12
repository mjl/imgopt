"""Messages, progress lines and the final summary."""

import sys
import threading
from dataclasses import dataclass

_lock = threading.Lock()


def warn(msg: str) -> None:
    with _lock:
        print(f"imgopt: {msg}", file=sys.stderr, flush=True)


def pct(before: int, after: int) -> str:
    return f"{(before - after) * 100 / before:.1f}"


def display(path: str) -> str:
    return path.removeprefix("./")


@dataclass
class Result:
    path: str
    before: int
    after: int
    note: str = ""
    kept: int = 0      # size of an original left next to its converted copy
    ok: bool = True    # False if something couldn't be written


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
            line = f"{(r.before - r.after) * 100 / r.before:6.1f}%  {r.before:8d} -> {r.after:8d}  {name}"
        else:
            line = f"    --   {r.before:8d}             {name}"
        if self.progress:
            line = f"[{self.done:{len(str(self.total))}d}/{self.total}] {line}"
        with _lock:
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
