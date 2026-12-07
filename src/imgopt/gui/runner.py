# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""The work behind the app window, without AppKit: files and folders dropped
on it are optimized one drop at a time in a background thread; the window
reads the rows and totals from the main thread."""

import contextlib
import os
import queue
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Any

from imgopt.api import optimize_all
from imgopt.config import load, resolve
from imgopt.files import find_images
from imgopt.report import Result, collect, saving


class State(Enum):
    WAITING = "Waiting"
    RUNNING = "Running"
    DONE = "Done"
    STOPPED = "Stopped"


@dataclass
class Row:
    """A file in the table."""

    path: str
    before: int
    state: State = State.WAITING
    step: str = ""                  # while running, e.g. "trying avif"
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
    def warnings(self) -> list[str]:
        return self.result.warnings if self.result else []

    @property
    def status(self) -> str:
        match self.state, self.result:
            case State.RUNNING, _:
                return (self.step or "running").capitalize()
            case State.DONE, Result() as r:
                return outcome(r) + (" (dry run)" if self.dry_run else "")
            case state, _:
                return state.value


def outcome(r: Result) -> str:
    """What happened to a file, in a few words."""
    if not r.ok:
        return "Failed"
    if r.converted:
        original = "kept" if r.kept else "to Trash"
        return f"→ {os.path.basename(r.converted)}, original {original}"
    return "Optimized" if r.after < r.before else "No gain"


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
        """Drop the queued batches; the running one stops after its next
        file (files being processed finish their writes)."""
        with self._lock:
            self._generation += 1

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

    def counts(self) -> dict[State, int]:
        counts = dict.fromkeys(State, 0)
        for row in self.rows:
            counts[row.state] += 1
        return counts

    def summary(self) -> str:
        """Totals of the files done, and what is still to do."""
        done = [r for r in self.rows if r.state is State.DONE and r.result]
        parts = []
        if done:
            before = sum(r.result.before for r in done if r.result)
            after = sum(r.result.after for r in done if r.result)
            verb = "would save" if all(r.dry_run for r in done) else "saved"
            share = f" ({saving(before, after):.1f}%)" if before else ""
            n = len(done)
            parts.append(f"{n} file{'s' if n != 1 else ''}: {size_text(before)} → {size_text(after)}, "
                         f"{verb} {size_text(before - after)}{share}")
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
        if self._stopped(generation):
            return
        with collect() as warnings:   # warnings of this thread: unreadable folders, missing tools
            files, _ = find_images(paths)
            files = self._add(files, bool(options.get("dry_run")))
            results = None
            try:
                if files:
                    results = optimize_all(files, progress=self._progress, **options)
            except (ValueError, OSError) as e:
                warnings.append(str(e))
        for w in warnings:
            self._message(w)
        if results is not None:
            with contextlib.closing(results):
                for result in results:
                    self._update(result.path, state=State.DONE, result=result, step="")
                    if self._stopped(generation):
                        break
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
    """N bytes as Finder shows it (decimal units)."""
    if n < 1000:
        return f"{n} bytes"
    value = float(n)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1000
        if value < 1000 or unit == "TB":
            break
    return f"{value:.1f} {unit}" if value < 100 else f"{value:.0f} {unit}"
