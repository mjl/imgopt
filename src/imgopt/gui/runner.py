# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""The work behind the app window, without AppKit: files and folders dropped
on it are optimized one drop at a time in a background thread; the window
reads the rows and totals from the main thread."""

import contextlib
import os
import queue
import re
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from imgopt.api import optimize_all
from imgopt.config import load, resolve
from imgopt.files import IMAGE_EXTS, find_images
from imgopt.report import Result, collect, saving
from imgopt.settings import file_type
from imgopt.tools import Cancel


class State(Enum):
    WAITING = "Waiting"
    RUNNING = "Running"
    DONE = "Done"
    STOPPED = "Stopped"


# Below this percentage saved, a file shows as "No gain" (it is still
# written: the saving is real, if not worth mentioning)
MIN_GAIN = 1.0


class Info(Enum):
    """A piece of a file's second status line, shown with an icon."""

    STEP = "step"           # while running: "Trying avif"
    FORMAT = "format"       # the format change: "PNG → WEBP"
    TRASHED = "trashed"     # the original, after a conversion
    KEPT = "kept"
    NOTE = "note"           # what the command line shows after the name
    COPIES = "copies"       # --also
    DRY_RUN = "dry run"


Detail = list[tuple[Info, str]]


# a conversion not written, its target existing: "(would be 1234 bytes)"
_WOULD_BE = re.compile(r"\(would be (\d+) bytes\)")


class Kind(Enum):
    """What the window's status badge says; the label is the value."""

    WAITING = "Waiting"
    RUNNING = "Working"
    OPTIMIZED = "Optimized"
    CONVERTED = "Converted"
    NO_GAIN = "No gain"
    FAILED = "Failed"
    STOPPED = "Stopped"


@dataclass
class Row:
    """A file in the table."""

    path: str
    before: int
    state: State = State.WAITING
    step: str = ""                  # while running, e.g. "trying avif"
    started: float | None = None    # time.monotonic() when it started running
    result: Result | None = None    # when done
    dry_run: bool = False

    @property
    def after(self) -> int | None:
        return self.result.after if self.result else None

    @property
    def saved(self) -> float | None:
        """Percent saved, when done."""
        r = self.result
        return saving(r.before, r.after) if r and r.before else None

    @property
    def current(self) -> str:
        """The file now: the converted copy if there is one (the original
        may be in the Trash)."""
        r = self.result
        return r.converted if r and r.converted and os.path.exists(r.converted) else self.path

    @property
    def warnings(self) -> list[str]:
        return self.result.warnings if self.result else []

    @property
    def short_warnings(self) -> list[str]:
        """The warnings without the file's folder: the list shows it, and
        a full path pushes the gist out of sight."""
        folder = os.path.dirname(self.path) + os.sep
        return [_WOULD_BE.sub(lambda m: f"({size_text(int(m[1]))})", w.replace(folder, "")) for w in self.warnings]

    @property
    def status(self) -> str:
        match self.state, self.result:
            case State.RUNNING, _:
                return (self.step or "running").capitalize()
            case State.DONE, Result() as r:
                return outcome(r) + (" (dry run)" if self.dry_run else "")
            case state, _:
                return state.value

    @property
    def badge(self) -> tuple[Kind, str, Detail]:
        """The status as a badge, the detail shown after it, and more
        detail for a second line."""
        match self.state, self.result:
            case State.RUNNING, _:
                return Kind.RUNNING, "", [(Info.STEP, self.step.capitalize())] if self.step else []
            case State.DONE, Result() as r:
                headline, more = result_detail(r)
                if self.dry_run:
                    more.append((Info.DRY_RUN, "dry run"))
                return result_kind(r), headline, more
            case State.STOPPED, _:
                return Kind.STOPPED, "", []
        return Kind.WAITING, "", []


def result_kind(r: Result) -> Kind:
    if not r.ok:
        return Kind.FAILED
    if r.converted:
        return Kind.CONVERTED
    return Kind.OPTIMIZED if saving(r.before, r.after) >= MIN_GAIN else Kind.NO_GAIN


def _format(path: str) -> str:
    return file_type(Path(path)).upper()


def result_detail(r: Result) -> tuple[str, Detail]:
    """What became of a file, for the badge: nothing after it (the badge
    says it); and more: the format change and the original's fate, the note
    the command line shows (the quality -Q chose, why it was left
    untouched), the extra copies."""
    if r.converted:
        more = [(Info.FORMAT, f"{_format(r.path)} → {_format(r.converted)}"),
                (Info.KEPT, "original kept") if r.kept else (Info.TRASHED, "original in Trash")]
    else:
        more = [(Info.NOTE, note)] if (note := r.note.strip("[]()")) else []
    if r.copies:
        more.append((Info.COPIES, "also " + ", ".join(_format(c) for c in r.copies)))
    return "", more


def converted_text(r: Result) -> str:
    original = "kept" if r.kept else "to Trash"
    return f"→ {os.path.basename(r.converted or '')}, original {original}"


def outcome(r: Result) -> str:
    """What happened to a file, in a few words."""
    kind = result_kind(r)
    return converted_text(r) if kind is Kind.CONVERTED else kind.value


@dataclass(frozen=True)
class Totals:
    """The numbers behind the window's header and footer."""

    files: int          # rows done, with a result
    before: int         # their sizes
    after: int
    dry_run: bool       # all of them were dry runs
    finished: int       # rows done or stopped
    total: int          # all rows

    @property
    def saved(self) -> int:
        return self.before - self.after

    @property
    def share(self) -> float:
        """Percent saved; 0 when nothing is done."""
        return saving(self.before, self.after) if self.before else 0.0


class Runner:
    """Runs the drops (batches) in a background thread, one at a time, each
    with the jobs in parallel.

    The rows are read by the main thread while this thread changes them:
    rows are only appended, or replaced as a whole by clear(), and their
    fields are set one at a time, which the GIL keeps consistent enough for
    display. poll() says which rows changed since the last call."""

    def __init__(self) -> None:
        self.rows: list[Row] = []
        self._index: dict[str, int] = {}
        self._changed: set[int] = set()
        self._messages: list[str] = []     # not about one file: bad options, missing tools
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._busy = 0                     # batches queued or running
        # stop() bumps this; a batch submitted before stops, later ones run
        self._generation = 0
        self._cancel: Cancel | None = None   # stops the running batch's tools
        self._dropped: list[str] = []        # the paths of batches stop() dropped before they ran
        self._queue: queue.Queue[tuple[list[str], dict[str, Any], int]] = queue.Queue()
        # daemon: quitting must not wait for queued drops; stop() first to
        # let running files finish their writes
        threading.Thread(target=self._work, name="imgopt-runner", daemon=True).start()

    def submit(self, paths: list[str], options: dict[str, Any]) -> None:
        """Optimize the files and folders PATHS with optimize_all OPTIONS,
        after the drops before."""
        with self._lock:
            self._busy += 1
            self._queue.put((paths, options, self._generation))

    def stop(self) -> None:
        """Drop the queued batches, and stop the running one at once: its
        image tools are terminated (they only write temporary files); files
        being written finish their writes."""
        with self._lock:
            self._generation += 1
            cancel = self._cancel
        if cancel is not None:
            cancel.set()

    @property
    def running(self) -> bool:
        return self._busy > 0

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until all batches are done; False on timeout."""
        with self._idle:
            return self._idle.wait_for(lambda: self._busy == 0, timeout)

    def poll(self) -> tuple[list[int], list[str]]:
        """The indexes of the rows changed since the last call, and the new
        messages."""
        with self._lock:
            changed, self._changed = sorted(self._changed), set()
            messages, self._messages = self._messages, []
        return changed, messages

    def clear(self) -> None:
        """Remove the rows that are done or stopped."""
        with self._lock:
            self.rows = [r for r in self.rows if r.state in (State.WAITING, State.RUNNING)]
            self._index = {r.path: i for i, r in enumerate(self.rows)}
            self._changed = set()
            self._dropped = []

    def can_resume(self) -> bool:
        with self._lock:
            return bool(self._dropped) or any(r.state is State.STOPPED for r in self.rows)

    def resume(self, options: dict[str, Any]) -> None:
        """Run what stop() stopped again, with OPTIONS (the settings may have
        changed meanwhile): the files stopped, and the drops not started."""
        with self._lock:
            paths = [r.path for r in self.rows if r.state is State.STOPPED] + self._dropped
            self._dropped = []
        if paths:
            self.submit(list(dict.fromkeys(paths)), options)

    def _redoable(self) -> list[tuple[int, str]]:
        """The rows done that can run again, and the file each runs, as it is
        now: the row's file if it is still there (also a converted one's
        original, kept: with the formats tried, that converts it again), or
        else its converted copy, if imgopt takes that format (not WebP,
        AVIF, JPEG XL) and it has no row of its own. Lock held."""
        todo = []
        for i, row in enumerate(self.rows):
            if row.state is not State.DONE:
                continue
            if os.path.exists(row.path):
                todo.append((i, row.path))
            elif ((current := row.current) != row.path and current not in self._index
                  and os.path.splitext(current)[1].lower() in IMAGE_EXTS):
                todo.append((i, current))
        return todo

    def can_redo(self) -> bool:
        with self._lock:
            return bool(self._redoable())

    def redo(self, options: dict[str, Any]) -> None:
        """Run the files done again (see _redoable), with OPTIONS (the
        settings may have changed meanwhile). They run as they are now, the
        results of the run before: lossy settings compress again what was
        compressed already. A row running its converted copy moves to it."""
        with self._lock:
            todo = self._redoable()
            for i, path in todo:
                row = self.rows[i]
                if path != row.path:
                    del self._index[row.path]
                    self._index[path] = i
                    row.path = path
        if todo:
            self.submit([path for _, path in todo], options)

    def counts(self) -> dict[State, int]:
        counts = dict.fromkeys(State, 0)
        for row in self.rows:
            counts[row.state] += 1
        return counts

    def totals(self) -> Totals:
        rows = list(self.rows)   # one snapshot: the worker thread appends
        done = [r for r in rows if r.state is State.DONE and r.result]
        results = [r.result for r in done if r.result]
        return Totals(
            files=len(done),
            before=sum(r.before for r in results),
            after=sum(r.after for r in results),
            dry_run=bool(done) and all(r.dry_run for r in done),
            finished=sum(r.state in (State.DONE, State.STOPPED) for r in rows),
            total=len(rows),
        )

    def summary(self) -> str:
        """Totals of the files done, and what is still to do."""
        t = self.totals()
        parts = []
        if t.files:
            verb = "would save" if t.dry_run else "saved"
            share = f" ({t.share:.1f}%)" if t.before else ""
            n = t.files
            parts.append(f"{n} file{'s' if n != 1 else ''}: {size_text(t.before)} → {size_text(t.after)}, "
                         f"{verb} {size_text(t.saved)}{share}")
        counts = self.counts()
        todo = [f"{counts[s]} {s.value.lower()}" for s in (State.RUNNING, State.WAITING) if counts[s]]
        return " · ".join(parts + todo)

    def _work(self) -> None:
        while True:
            paths, options, generation = self._queue.get()
            try:
                self._run(paths, options, generation)
            except Exception as e:   # a bug must not end the thread
                self._message(f"{e!r}")
            finally:
                with self._idle:
                    self._busy -= 1
                    self._idle.notify_all()

    def _stopped(self, generation: int) -> bool:
        return generation != self._generation

    def _run(self, paths: list[str], options: dict[str, Any], generation: int) -> None:
        cancel = Cancel()
        with self._lock:
            if self._stopped(generation):
                self._dropped.extend(paths)   # for resume()
                return
            self._cancel = cancel
        try:
            self._run_batch(paths, options, cancel)
        finally:
            with self._lock:
                self._cancel = None

    def _run_batch(self, paths: list[str], options: dict[str, Any], cancel: Cancel) -> None:
        with collect() as warnings:   # warnings of this thread: unreadable folders, missing tools
            files, _ = find_images(paths)
            files = self._add(files, bool(options.get("dry_run")))
            results = None
            try:
                if files:
                    results = optimize_all(files, progress=self._progress, cancel=cancel, **options)
            except (ValueError, OSError) as e:
                warnings.append(str(e))
        for w in warnings:
            self._message(w)
        if results is not None:
            with contextlib.closing(results):
                for result in results:   # when stopped: those that finished first
                    self._update(result.path, state=State.DONE, result=result, step="")
        with self._lock:   # not done: stopped, or the options were bad
            for path in files:
                i = self._index.get(path)
                if i is not None and self.rows[i].state in (State.WAITING, State.RUNNING):
                    self.rows[i].state, self.rows[i].step = State.STOPPED, ""
                    self._changed.add(i)

    def _add(self, files: list[str], dry_run: bool) -> list[str]:
        """Add rows for FILES, or reset those of files done before; returns
        the files to run (not those waiting or running in another batch)."""
        sizes = {}
        for f in files:
            try:
                sizes[f] = os.stat(f).st_size
            except OSError:
                sizes[f] = 0
        todo = []
        with self._lock:
            for f in files:
                row = Row(f, sizes[f], dry_run=dry_run)
                if (i := self._index.get(f)) is None:
                    self._index[f] = i = len(self.rows)
                    self.rows.append(row)
                elif self.rows[i].state in (State.WAITING, State.RUNNING):
                    continue
                else:
                    self.rows[i] = row
                self._changed.add(i)
                todo.append(f)
        return todo

    def _progress(self, path: str, step: str | None) -> None:
        if step is not None:
            with self._lock:
                i = self._index.get(path)
                if i is not None and self.rows[i].started is None:
                    self.rows[i].started = time.monotonic()
            self._update(path, state=State.RUNNING, step=step)

    def _update(self, path: str, **fields: Any) -> None:
        with self._lock:
            i = self._index.get(path)
            if i is None:   # cleared meanwhile
                return
            for k, v in fields.items():
                setattr(self.rows[i], k, v)
            self._changed.add(i)

    def _message(self, text: str) -> None:
        with self._lock:
            self._messages.append(text)


def presets() -> list[str]:
    """The presets in the config file. Raises ValueError for a bad config
    file."""
    return list(load().presets)


def preset_values(preset: str | None) -> dict[str, Any]:
    """The values in force for PRESET (None: the config file's defaults), as
    optimize_all options, for the window's controls. best has exclude
    applied. Raises ValueError for a bad config file or preset."""
    return resolve(load(), preset, {}).options()


def run_options(preset: str | None, controls: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    """optimize_all options: the CONTROLS (as from preset_values) override
    PRESET, which overrides the config file, as on the command line."""
    options = dict(controls, exclude=[], dry_run=dry_run)   # best shown has exclude applied already
    if "perception_quality" in options and options["perception_quality"] is None:
        options["perception_quality"] = "off"   # None would mean "not given": the preset's would apply
    if not options.get("best"):
        options["replace"] = False
    if preset:
        options["preset"] = preset
    cfg = load()
    if cfg.found:   # the library reads the config file only when told to
        options["config"] = cfg.path
    return options


def size_text(n: int) -> str:
    """N bytes, short: decimal units as Finder's, abbreviated to b, k, m, g,
    t (the list's columns are narrow)."""
    if n < 1000:
        return f"{n}b"
    value = float(n)
    for unit in "kmgt":
        value /= 1000
        if value < 1000 or unit == "t":
            break
    return f"{value:.1f}{unit}" if value < 100 else f"{value:.0f}{unit}"
