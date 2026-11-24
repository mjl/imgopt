"""Processing files: optimize in place, convert, apply the thresholds,
write the results."""

import os
import shutil
import tempfile
import threading
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from imgopt.convert import encode
from imgopt.exif import jpeg_orientation, set_orientation
from imgopt.files import Placed, place_new, replace_file, trash
from imgopt.optimizers import OPTIMIZERS, Best, mozjpeg_optimize
from imgopt.report import Result, collect, display, pct, step, steps, warn
from imgopt.settings import Settings


@dataclass
class Conversion:
    path: Path      # encoded file in the temp folder
    size: int
    fmt: str
    target: Path    # where it goes, next to the original


def file_type(path: Path) -> str:
    ext = path.suffix.lower().removeprefix(".")
    return "jpg" if ext == "jpeg" else ext


Progress = Callable[[str, str | None], None]


def process_all(names: list[str], s: Settings, jobs: int,
                progress: Progress | None = None) -> Generator[tuple[str, Result | None], None, None]:
    """Process NAMES in JOBS threads, yielding (name, result) as each file
    finishes. PROGRESS, if given, is called from the threads with (name,
    step) as a file moves on, and (name, None) when it is done. If the caller
    stops early (Ctrl-C, or leaving the loop), files not started yet are
    dropped, and running jobs finish any write they started."""
    cancel = threading.Event()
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
    with collect() as warnings, steps(on_step):
        try:
            result = process(name, s, cancel)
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

    # A rotated JPEG (phone photo) would show sideways without its EXIF
    # orientation: when stripping metadata, put that tag back.
    keep = s.keep_meta
    orientation = jpeg_orientation(f) if ext == "jpg" and not keep else None
    if orientation == 1:
        orientation = None

    step("optimizing")
    with tempfile.TemporaryDirectory(prefix="imgopt.") as d:
        tmp = Path(d)
        best = Best(tmp / f"best.{ext}", before)
        try:
            shutil.copyfile(f, best.path)
        except OSError as e:
            warn(f"cannot read {display(name)}: {e.strerror}")
            return Result(name, before, before, ok=False)
        OPTIMIZERS[ext](best, tmp, s, keep)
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
                OPTIMIZERS[ext](best, tmp, s, keep)
        after = best.size
        if cancel.is_set():
            return None

        # Conversions start from the original when lossy (no double
        # re-encoding), else from the lossless-optimized copy; both are
        # already stripped of metadata. A remaining orientation tag must
        # survive the conversion.
        src = original if s.lossy else best.path
        ckeep = keep or orientation is not None
        win = None if ext == "svg" else _best_conversion(src, ext, f, after, tmp, s, ckeep)
        extras = [] if ext == "svg" or s.dry_run else _extra_copies(src, original, ext, f, tmp, s, ckeep)
        if cancel.is_set():
            return None

        # apply the --min-saving threshold
        note = ""
        if win and not s.enough(before, win.size):
            win = None
        if after < before and not s.enough(before, after):
            note = f"(only {pct(before, after)}% < {s.min_saving:g}%, untouched)"
            after = before
        # --replace: the original goes to the Trash as it was, not re-encoded
        if win and s.replace:
            after = before

        ok = True
        copies = []
        if not s.dry_run:
            if after < before:
                if replace_file(best.path, f):
                    _keep_date(f, stat, s)
                else:
                    warn(f"failed to write {display(name)}")
                    after, ok = before, False
            if win:
                match place_new(win.path, win.target):
                    case Placed.OK:
                        _keep_date(win.target, stat, s)
                    case Placed.EXISTS:
                        _exists(win)
                        win = None
                    case Placed.FAILED:
                        warn(f"failed to write {display(str(win.target))}")
                        win, ok = None, False
            for fmt, path in extras:
                target = f.with_suffix(f".{fmt}")
                match place_new(path, target):
                    case Placed.OK:
                        _keep_date(target, stat, s)
                        copies.append(str(target))
                    case Placed.FAILED:
                        warn(f"failed to write {display(str(target))}")
                        ok = False

    if not win:
        return Result(name, before, after, note, ok=ok, copies=copies)
    kept = after
    if s.replace:
        kept = 0
        if not s.dry_run and not trash(f):
            kept, ok = after, False
    note = f"[{ext} -> {win.fmt}: {win.target.name}]"
    if after < before:
        note += f", original {pct(before, after)}% smaller in place"
    return Result(name, before, win.size, note, kept, ok, str(win.target), copies)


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


def _best_conversion(src: Path, ext: str, f: Path, size: int, tmp: Path, s: Settings,
                     keep: bool) -> Conversion | None:
    """--best: the smallest conversion that beats SIZE and whose name is free.
    With --max a JPEG is also encoded losslessly from its pixels as AVIF and
    WebP."""
    win = None
    pixels = s.max_effort and ext == "jpg"
    for fmt in s.best:
        if fmt == ext:
            continue
        step(f"trying {fmt}")
        out = tmp / f"c.{fmt}"
        if encode(src, ext, fmt, out, s, lossy=s.lossy, keep=keep, pixels=pixels):
            csize = out.stat().st_size
            if csize < (win.size if win else size):
                win = Conversion(out, csize, fmt, f.with_suffix(f".{fmt}"))
    if win and win.target.exists():
        _exists(win)
        return None
    return win


def _extra_copies(src: Path, original: Path, ext: str, f: Path, tmp: Path, s: Settings,
                  keep: bool) -> list[tuple[str, Path]]:
    """--also: copies in other formats, lossless where possible (from SRC), else
    lossy at -q (from ORIGINAL); formats whose file already exists are skipped."""
    copies = []
    for fmt in s.also:
        out = tmp / f"a.{fmt}"
        if fmt == ext or f.with_suffix(f".{fmt}").exists():
            continue
        step(f"copy {fmt}")
        if (encode(src, ext, fmt, out, s, lossy=s.lossy, keep=keep)
                or encode(original, ext, fmt, out, s, lossy=True, keep=keep)):
            copies.append((fmt, out))
    return copies
