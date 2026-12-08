# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Processing files: optimize in place, convert, apply the thresholds,
write the results."""

import dataclasses
import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from imgopt import perceptual
from imgopt.convert import encode
from imgopt.exif import jpeg_orientation, set_orientation
from imgopt.files import Placed, place_new, replace_file, trash
from imgopt.optimizers import OPTIMIZERS, Best, mozjpeg_optimize
from imgopt.report import Result, collect, display, pct, step, steps, warn
from imgopt.settings import Settings, file_type
from imgopt.tools import Cancelled, cancelled_by


@dataclass
class Conversion:
    path: Path      # encoded file in the temp folder
    size: int
    fmt: str
    target: Path    # where it goes, next to the original
    note: str = ""  # -Q: the quality used


@dataclass
class Job:
    """A file being processed."""

    name: str       # as given, for messages
    f: Path
    ext: str        # its type, see file_type()
    tmp: Path       # its temp folder
    s: Settings
    stat: os.stat_result   # before any change
    note: str = ""  # -Q: the quality used in place

    @property
    def before(self) -> int:
        return self.stat.st_size

    @cached_property
    def reference(self) -> perceptual.Reference:
        """-Q: the source to score lossy results against. The original that
        conversions start from may be a stripped copy: same pixels."""
        return perceptual.Reference(self.f)


@dataclass
class Outcome:
    """What becomes of a file once optimized and converted."""

    in_place: int   # the size of the file itself: optimized, or as before if left untouched
    win: Conversion | None   # the conversion that won, if any
    note: str = ""
    copies: list[str] = field(default_factory=list)   # --also copies written
    ok: bool = True


Progress = Callable[[str, str | None], None]


def process_all(names: list[str], s: Settings, jobs: int, progress: Progress | None = None,
                cancel: threading.Event | None = None) -> Generator[tuple[str, Result | None], None, None]:
    """Process NAMES in JOBS threads, yielding (name, result) as each file
    finishes. PROGRESS, if given, is called from the threads with (name,
    step) as a file moves on, and (name, None) when it is done. If the caller
    stops early (Ctrl-C, or leaving the loop), files not started yet are
    dropped, and running jobs finish any write they started. Setting CANCEL
    does the same while the caller goes on reading: the files stopped are
    yielded with None; a tools.Cancel also stops their running tools."""
    cancel = cancel or threading.Event()
    pool = ThreadPoolExecutor(jobs)
    try:
        futures = {pool.submit(_process_one, name, s, cancel, progress): name for name in names}
        for future in as_completed(futures):
            yield futures[future], future.result()
    except BaseException:
        cancel.set()
        pool.shutdown(cancel_futures=True)
        raise
    pool.shutdown()


def _process_one(name: str, s: Settings, cancel: threading.Event, progress: Progress | None) -> Result | None:
    on_step = (lambda what: progress(name, what)) if progress else None
    with collect() as warnings, steps(on_step), cancelled_by(cancel):
        try:
            result = process(name, s, cancel)
        except Cancelled:   # nothing written: tools only write temp files
            result = None
        except Exception as e:   # one bad file must not stop the run
            warn(f"{name}: {e!r}")
            result = Result(name, 0, 0, ok=False)
        finally:
            if progress:
                progress(name, None)
    if result:
        result.warnings = warnings
    return result


def process(name: str, s: Settings, cancel: threading.Event) -> Result | None:
    """Optimize the image NAME. None if it isn't handled or was cancelled
    (Ctrl-C); files are never left half-written."""
    f = Path(name)
    ext = file_type(f)
    if ext not in OPTIMIZERS or cancel.is_set():
        return None
    try:
        stat = f.stat()
    except OSError as e:
        warn(f"{display(name)}: {e.strerror}")
        return Result(name, 0, 0, ok=False)
    before = stat.st_size
    if before == 0:
        return None
    orientation = _orientation(f, ext, s)

    step("optimizing")
    with tempfile.TemporaryDirectory(prefix="imgopt.") as d:
        job = Job(name, f, ext, Path(d), s, stat)
        optimized = _optimize(job, orientation)
        if optimized is None:
            return Result(name, before, before, ok=False)
        best, original, ckeep = optimized
        if cancel.is_set():
            return None

        # Conversions start from the original when lossy (no double
        # re-encoding), else from the lossless-optimized copy; both are
        # already stripped of metadata.
        src = original if s.lossy else best.path
        win = None if ext == "svg" else _best_conversion(job, src, best.size, ckeep)
        extras = [] if ext == "svg" or s.dry_run else _extra_copies(job, src, original, ckeep)
        if cancel.is_set():
            return None

        out = _thresholds(s, before, best.size, win)
        if not s.dry_run:
            _write(job, best, out, extras)
    return _result(job, out)


def _orientation(f: Path, ext: str, s: Settings) -> int | None:
    """The EXIF orientation of the JPEG F, if not upright and metadata is
    being stripped: a rotated JPEG (phone photo) would show sideways
    without it, so it is put back."""
    orientation = jpeg_orientation(f) if ext == "jpg" and not s.keep_meta else None
    return None if orientation == 1 else orientation


def _optimize(job: Job, orientation: int | None) -> tuple[Best, Path, bool] | None:
    """Optimize JOB's file into its temp folder, putting ORIENTATION back.
    Returns the optimized copy, the original for conversions to start from
    (if stripped, with ORIENTATION), and whether conversions keep metadata;
    None if the file can't be read."""
    f, ext, tmp, s = job.f, job.ext, job.tmp, job.s
    keep = s.keep_meta
    best = Best(tmp / f"best.{ext}", job.before)
    try:
        shutil.copyfile(f, best.path)
    except OSError as e:
        warn(f"cannot read {display(job.name)}: {e.strerror}")
        return None
    _in_place(job, best, keep)
    original = f
    if orientation:
        stripped = _stripped(f, orientation, tmp)
        if stripped and set_orientation(best.path, orientation):
            best.refresh()
            original = stripped
        else:   # can't put the tag back: start over, keeping all metadata
            shutil.copyfile(f, best.path)
            best.refresh()
            keep, orientation = True, None
            _in_place(job, best, keep)
    # a remaining orientation tag must survive the conversions
    return best, original, keep or orientation is not None


def _in_place(job: Job, best: Best, keep: bool) -> None:
    """Run the optimizers for JOB's type on BEST; KEEP: keep metadata. With
    -Q, their lossy step at the quality perceptual.encode finds, or none if
    -Q isn't reached."""
    optimize, s = OPTIMIZERS[job.ext], job.s
    if s.perception_quality is None or job.ext == "svg":   # svgo is never lossy
        optimize(best, job.tmp, s, keep)
        return

    def produce(sq: Settings, path: Path) -> bool:
        shutil.copyfile(best.path, path)   # a fresh copy for each probe
        optimize(Best(path, best.size), path.parent, sq, keep)
        return True

    out = job.tmp / f"perceptual.{job.ext}"
    # Probes without --max: it only changes the lossless steps (oxipng's
    # effort), not the lossy steps' pixels, so the scores are the same, and
    # the full-effort lossless pass runs once on the result instead of on
    # every probe. Not oriented: the optimizers keep the pixels as stored,
    # but may strip the EXIF orientation (_optimize puts it back afterwards).
    ok, job.note = perceptual.encode(produce, out, dataclasses.replace(s, max=False), job.reference, oriented=False)
    if ok:
        best.consider(out)
    if not ok or s.max:   # -Q not reached: lossless only
        optimize(best, job.tmp, dataclasses.replace(s, lossy=False), keep)


def _thresholds(s: Settings, before: int, optimized: int, win: Conversion | None) -> Outcome:
    """Apply --min-saving to the OPTIMIZED size and the conversion WIN, and
    --replace."""
    out = Outcome(optimized, win)
    if win and not _enough(s, before, win.size):
        out.win = None
    if optimized < before and not _enough(s, before, optimized):
        out.note = f"(only {pct(before, optimized)}% < {s.min_saving:g}%, untouched)"
        out.in_place = before
    # --replace: the original goes to the Trash as it was, not re-encoded
    if out.win and s.replace:
        out.in_place = before
    return out


def _enough(s: Settings, before: int, after: int) -> bool:
    """True if AFTER is smaller than BEFORE by at least --min-saving percent."""
    # not report.saving(): integers, so no float rounding at the threshold
    return after < before and (before - after) * 100 >= s.min_saving * before


def _write(job: Job, best: Best, out: Outcome, extras: list[tuple[str, Path]]) -> None:
    """Write the optimized file BEST in place, the conversion and the EXTRAS
    next to it, as OUT says; OUT is updated with what failed."""
    f, before = job.f, job.before
    if out.in_place < before:
        if replace_file(best.path, f):
            _keep_date(f, job.stat, job.s)
        else:
            warn(f"failed to write {display(job.name)}")
            out.in_place, out.ok = before, False
    if out.win:
        match _place(job, out.win.path, out.win.target):
            case Placed.EXISTS:
                _exists(out.win)
                out.win = None
            case Placed.FAILED:
                out.win, out.ok = None, False
    for fmt, path in extras:
        target = f.with_suffix(f".{fmt}")
        match _place(job, path, target):
            case Placed.OK:
                out.copies.append(str(target))
            case Placed.FAILED:
                out.ok = False
            # EXISTS: created since _extra_copies checked; silently skipped


def _place(job: Job, src: Path, target: Path) -> Placed:
    """Move SRC to TARGET unless that exists, giving it the original's date;
    warns if it fails (not if TARGET exists)."""
    placed = place_new(src, target)
    match placed:
        case Placed.OK:
            _keep_date(target, job.stat, job.s)
        case Placed.FAILED:
            warn(f"failed to write {display(str(target))}")
    return placed


def _result(job: Job, out: Outcome) -> Result:
    """The Result of OUT; with --replace, moves the original to the Trash."""
    name, before, s, win = job.name, job.before, job.s, out.win
    if not win:
        note = out.note or (f"[{job.note}]" if job.note else "")
        return Result(name, before, out.in_place, note, ok=out.ok, copies=out.copies)
    kept, ok = out.in_place, out.ok
    if s.replace:
        kept = 0
        if not s.dry_run and not trash(job.f):
            kept, ok = out.in_place, False
    q = f", {win.note}" if win.note else ""
    note = f"[{job.ext} -> {win.fmt}: {win.target.name}{q}]"
    if out.in_place < before:
        note += f", original {pct(before, out.in_place)}% smaller in place"
    return Result(name, before, win.size, note, kept, ok, str(win.target), out.copies)


def _stripped(f: Path, orientation: int, tmp: Path) -> Path | None:
    """Copy of the JPEG F with only its colour profile and ORIENTATION as
    metadata, image data untouched."""
    out = tmp / "stripped.jpg"
    data = mozjpeg_optimize(f.read_bytes(), keep=False)
    if data is None:
        return None
    out.write_bytes(data)
    return out if set_orientation(out, orientation) else None


def _exists(win: Conversion) -> None:
    warn(f"{display(str(win.target))} exists, not overwriting (would be {win.size} bytes)")


def _keep_date(path: Path, stat: os.stat_result, s: Settings) -> None:
    """--keep-dates: give PATH the original's access and modification times."""
    if s.keep_dates:
        try:
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        except OSError as e:
            warn(f"could not keep the date of {display(str(path))}: {e.strerror}")


def _best_conversion(job: Job, src: Path, size: int, keep: bool) -> Conversion | None:
    """--best: the smallest conversion of SRC that beats SIZE and whose name
    is free; KEEP: keep metadata. With --max a JPEG is also encoded
    losslessly from its pixels as AVIF and WebP."""
    f, ext, tmp, s = job.f, job.ext, job.tmp, job.s
    win = None
    pixels = s.max and ext == "jpg"
    for fmt in s.best:
        if fmt == ext:
            continue
        step(f"trying {fmt}")
        out = tmp / f"c.{fmt}"
        if (note := _encode(job, src, fmt, out, lossy=s.lossy, keep=keep, pixels=pixels)) is not None:
            csize = out.stat().st_size
            if csize < (win.size if win else size):
                win = Conversion(out, csize, fmt, f.with_suffix(f".{fmt}"), note)
    if win and win.target.exists():
        _exists(win)
        return None
    return win


def _extra_copies(job: Job, src: Path, original: Path, keep: bool) -> list[tuple[str, Path]]:
    """--also: copies in other formats, lossless where possible (from SRC), else
    lossy at -q (from ORIGINAL); formats whose file already exists are skipped.
    KEEP: keep metadata."""
    f, ext, tmp, s = job.f, job.ext, job.tmp, job.s
    copies = []
    for fmt in s.also:
        out = tmp / f"a.{fmt}"
        if fmt == ext or f.with_suffix(f".{fmt}").exists():
            continue
        step(f"copy {fmt}")
        if (_encode(job, src, fmt, out, lossy=s.lossy, keep=keep) is not None
                or _encode(job, original, fmt, out, lossy=True, keep=keep) is not None):
            copies.append((fmt, out))
    return copies


def _encode(job: Job, src: Path, fmt: str, out: Path, *, lossy: bool, keep: bool, pixels: bool = False) -> str | None:
    """convert.encode SRC as FMT into OUT; with -Q, if LOSSY, at the quality
    perceptual.encode finds. The note on the quality used ("" without -Q);
    None if nothing was written."""
    def produce(s: Settings, path: Path) -> bool:
        return encode(src, job.ext, fmt, path, s, lossy=lossy, keep=keep, pixels=pixels)

    if not lossy or job.s.perception_quality is None:
        return "" if produce(job.s, out) else None
    ok, note = perceptual.encode(produce, out, job.s, job.reference, oriented=True)
    return note if ok else None
