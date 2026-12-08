# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Using imgopt from Python code.

    import imgopt

    r = imgopt.optimize("photo.jpg", lossy=True, quality=70)
    print(r.before, r.after, r.saved, r.converted)

    for r in imgopt.optimize_all(["img/", "logo.png"], best=["all"], jobs=4):
        ...   # each Result as soon as its file is done

Warnings go to the "imgopt" logger, and to each Result's warnings.
"""

import contextlib
import errno
import os
import threading
from collections.abc import Collection, Generator, Iterable
from pathlib import Path
from typing import Any, Literal, TypeAlias, TypedDict, Unpack

from imgopt.config import Config, default_path, load, resolve, validate
from imgopt.files import find_images
from imgopt.perceptual import problem
from imgopt.pipeline import Progress, process_all
from imgopt.report import Result
from imgopt.settings import Format, Settings
from imgopt.tools import warn_missing

# TypeAlias, not the type statement: that needs Python 3.12
PathLike: TypeAlias = str | os.PathLike[str]

_LIST_OPTIONS = ("best", "exclude", "also")


class Options(TypedDict, total=False):
    """Keyword options of optimize() and optimize_all(): the command's long
    option names with _ for -. Those not given come from the preset and
    config file if given, else from the built-in defaults."""

    lossy: bool
    """Allow lossy compression (also for conversions)."""
    quality: int
    """Quality for lossy encodes, 0-100 (default 80)."""
    perception_quality: int | Literal["off"]
    """Instead of quality, encode at the lowest quality whose result reaches
    this SSIMULACRA2 score against the source, 30-95 (90 visually lossless,
    80 high, 70 medium, 50 low); implies lossy. "off" turns off what a
    preset or config file sets. Needs djxl if best or also has jxl."""
    max: bool
    """Slowest, strongest settings."""
    keep_meta: bool
    """Keep EXIF, XMP and comments. By default they are stripped; colour
    profiles and the rotation of JPEGs are kept."""
    best: Collection[Format | Literal["all"]]
    """Also try these formats, e.g. ["avif", "webp"] or ["all"]; the
    smallest is written next to the original if it beats the optimized
    file. [] turns it off."""
    exclude: Collection[Format]
    """Formats to leave out of best; alone, implies best=["all"]."""
    also: Collection[Format]
    """Always write copies in these formats next to the original."""
    replace: bool
    """With best: move the original to the Trash when another format wins."""
    min_saving: float
    """Leave a file untouched unless it shrinks by at least this many
    percent."""
    keep_dates: bool
    """Keep modification dates; converted copies get the original's."""
    dry_run: bool
    """Only report what would be saved; change nothing."""
    preset: str
    """Use this preset from the config file."""
    config: PathLike
    """Config file to read (default: ~/.config/imgopt/config.toml). The
    config file is only read if preset or config is given."""


def optimize(path: PathLike, **options: Unpack[Options]) -> Result:
    """Optimize the image file PATH in place, as the imgopt command does.

    Args:
        path: A PNG, JPEG, GIF or SVG file.
        **options: See Options, e.g. lossy=True, quality=70,
            best=["avif", "webp"], min_saving=5, preset="web".

    Returns:
        A Result: sizes before and after, the converted copy and extra
        copies written, warnings.

    Raises:
        ValueError: A bad option or config file, or a file imgopt doesn't
            handle (not PNG, JPEG, GIF or SVG, or a symlink).
        OSError: PATH doesn't exist or is a folder.

    A file that couldn't be written is not an exception: its Result has
    ok=False and says why in warnings.
    """
    name = os.fspath(path)
    if os.path.isdir(name):
        raise IsADirectoryError(errno.EISDIR, "a folder; use optimize_all()", name)
    result = next(optimize_all([name], **options), None)
    if result is None:
        raise ValueError(f"{name}: not a PNG, JPEG, GIF or SVG file, or a symlink")
    return result


def optimize_all(paths: Iterable[PathLike], *, jobs: int | None = None, progress: Progress | None = None,
                 cancel: threading.Event | None = None, **options: Unpack[Options]) -> Generator[Result, None, None]:
    """Optimize image files, and the images in folders, in place and in
    parallel, as the imgopt command does. Files are processed as the
    returned iterator is consumed: use list() to get all results at once.

    Args:
        paths: Files and folders. Folders are searched recursively,
            skipping symlinks, .git, node_modules and .Trash.
        jobs: Parallel jobs (default: CPU count, half that with max).
        progress: Called with (path, step) as a file moves on, e.g.
            "optimizing", "trying avif", and with (path, None) when it is
            done. It is called from the worker threads, so it must be
            thread-safe, and quick.
        cancel: Stops the run from another thread when set, like leaving
            the loop, while the loop goes on to its end; use a
            Cancel to also stop the image tools running at once instead of
            letting them finish (with max effort, minutes).
        **options: See Options, as for optimize().

    Returns:
        A generator yielding a Result per image as soon as it is done, in
        the order they finish.

    Raises:
        ValueError: A bad option or config file, or perception_quality
            can't be used (no scorer, or no djxl for jxl).
        FileNotFoundError: A path doesn't exist.
        Both are raised by the call itself, before any file is touched.

    Stopping early (leaving the loop, or close()) drops the files not
    started yet; files being processed finish any write they started and
    are not yielded.
    """
    # checked here, not in the generator, so errors come from the call
    settings, jobs = _settings(dict(options, jobs=jobs))
    if why := problem(settings):
        raise ValueError(why)
    names = [os.fspath(p) for p in paths]
    for name in names:
        if not os.path.lexists(name):
            raise FileNotFoundError(errno.ENOENT, "no such file or directory", name)
    files, _ = find_images(names)
    warn_missing()
    return _results(files, settings, jobs, progress, cancel)


def _results(files: list[str], settings: Settings, jobs: int, progress: Progress | None,
             cancel: threading.Event | None) -> Generator[Result, None, None]:
    # closing(): when the caller stops early, close process_all right away
    # (cancelling the files not started), not whenever it is collected
    with contextlib.closing(process_all(files, settings, jobs, progress, cancel)) as results:
        for name, result in results:
            if result is None and cancel is not None and cancel.is_set():
                continue   # stopped: not yielded, as when leaving the loop
            yield result or Result(name, 0, 0)   # None: an empty file


def _settings(options: dict[str, Any]) -> tuple[Settings, int]:
    preset, config = options.pop("preset", None), options.pop("config", None)
    dry_run = options.pop("dry_run", False)
    for key in _LIST_OPTIONS:
        value = options.get(key)
        if isinstance(value, str) or not isinstance(value, Collection | None):
            raise ValueError(f'{key}: must be a collection of formats, e.g. ["avif", "webp"]')  # noqa: TRY004
        if value is not None:
            options[key] = list(value)
    given = validate({k: v for k, v in options.items() if v is not None}, "imgopt")
    cfg = load(Path(config) if config else None) if preset or config else Config(default_path())
    resolved = resolve(cfg, preset, given)
    return resolved.settings(dry_run), resolved.jobs()
