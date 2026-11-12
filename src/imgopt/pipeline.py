"""Processing one file: optimize in place, convert, apply the thresholds,
write the results."""

import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from imgopt.convert import encode
from imgopt.exif import jpeg_orientation
from imgopt.files import Placed, place_new, trash, write_in_place
from imgopt.optimize import OPTIMIZERS, Best
from imgopt.report import Result, display, pct, warn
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


def process(name: str, s: Settings, cancel: threading.Event) -> Result | None:
    """Optimize the image NAME. None if it isn't handled or was cancelled
    (Ctrl-C); files are never left half-written."""
    f = Path(name)
    ext = file_type(f)
    if ext not in OPTIMIZERS or cancel.is_set():
        return None
    try:
        before = f.stat().st_size
    except OSError as e:
        warn(f"{display(name)}: {e.strerror}")
        return Result(name, 0, 0, ok=False)
    if before == 0:
        return None

    # stripping EXIF from a rotated JPEG (phone photos) would show it sideways
    keep = s.keep_meta or (ext == "jpg" and jpeg_orientation(f) not in (None, 1))

    with tempfile.TemporaryDirectory(prefix="imgopt.") as d:
        tmp = Path(d)
        best = Best(tmp / f"best.{ext}", before)
        try:
            shutil.copyfile(f, best.path)
        except OSError as e:
            warn(f"cannot read {display(name)}: {e.strerror}")
            return Result(name, before, before, ok=False)
        OPTIMIZERS[ext](best, tmp, s, keep)
        after = best.size
        if cancel.is_set():
            return None

        # Conversions start from the original when lossy (no double
        # re-encoding), else from the lossless-optimized copy (already
        # stripped of metadata).
        src = f if s.lossy else best.path
        win = None if ext == "svg" else _best_conversion(src, ext, f, after, tmp, s, keep)
        extras = [] if ext == "svg" or s.dry_run else _extra_copies(src, ext, f, tmp, s, keep)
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
        if not s.dry_run:
            if after < before and not write_in_place(best.path, f):
                warn(f"failed to write {display(name)}")
                after, ok = before, False
            if win:
                match place_new(win.path, win.target):
                    case Placed.EXISTS:
                        warn(f"{display(str(win.target))} exists, not overwriting (would be {win.size} bytes)")
                        win = None
                    case Placed.FAILED:
                        warn(f"failed to write {display(str(win.target))}")
                        win, ok = None, False
            for fmt, path in extras:
                target = f.with_suffix(f".{fmt}")
                if place_new(path, target) is Placed.FAILED:
                    warn(f"failed to write {display(str(target))}")
                    ok = False

    if not win:
        return Result(name, before, after, note, ok=ok)
    kept = after
    if s.replace:
        kept = 0
        if not s.dry_run and not trash(f):
            kept, ok = after, False
    note = f"[{ext} -> {win.fmt}: {win.target.name}]"
    if after < before:
        note += f", original {pct(before, after)}% smaller in place"
    return Result(name, before, win.size, note, kept, ok)


def _best_conversion(src: Path, ext: str, f: Path, size: int, tmp: Path, s: Settings,
                     keep: bool) -> Conversion | None:
    """--best: the smallest conversion that beats SIZE and whose name is free."""
    win = None
    for fmt in s.best:
        out = tmp / f"c.{fmt}"
        if encode(src, ext, fmt, out, s, lossy=s.lossy, keep=keep):
            csize = out.stat().st_size
            if csize < (win.size if win else size):
                win = Conversion(out, csize, fmt, f.with_suffix(f".{fmt}"))
    if win and win.target.exists():
        warn(f"{display(str(win.target))} exists, not overwriting (would be {win.size} bytes)")
        return None
    return win


def _extra_copies(src: Path, ext: str, f: Path, tmp: Path, s: Settings, keep: bool) -> list[tuple[str, Path]]:
    """--also: copies in other formats, lossless where possible, else lossy at
    -q; formats whose file already exists are skipped."""
    copies = []
    for fmt in s.also:
        out = tmp / f"a.{fmt}"
        if f.with_suffix(f".{fmt}").exists():
            continue
        if (encode(src, ext, fmt, out, s, lossy=s.lossy, keep=keep)
                or encode(f, ext, fmt, out, s, lossy=True, keep=keep)):
            copies.append((fmt, out))
    return copies
