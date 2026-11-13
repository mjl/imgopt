"""Using imgopt from Python code.

    import imgopt

    r = imgopt.optimize("photo.jpg", lossy=True, quality=70)
    print(r.before, r.after, r.saved, r.converted)

    for r in imgopt.optimize_all(["img/", "logo.png"], best="all", jobs=4):
        ...

Warnings go to the "imgopt" logger, and to each Result's warnings.
"""

import errno
import os
from collections.abc import Iterable
from pathlib import Path

from imgopt.config import Config, default_path, load, resolve, validate
from imgopt.files import find_images
from imgopt.pipeline import process_all
from imgopt.report import Result
from imgopt.settings import Settings
from imgopt.tools import warn_missing

type PathLike = str | os.PathLike[str]


def optimize(path: PathLike, *, preset: str | None = None, config: PathLike | None = None,
             dry_run: bool = False, **options: object) -> Result:
    """Optimize the image file PATH in place, as the imgopt command does.

    OPTIONS are the command's long option names with _ for -, e.g.
    lossy=True, quality=70, keep_meta=True, best="avif,webp", min_saving=5.
    The config file is only read if PRESET or CONFIG (a config file) is
    given; OPTIONS override both.

    Raises ValueError for bad options, a config error or a file imgopt
    doesn't handle (not PNG, JPEG, GIF or SVG, or a symlink), and OSError
    if PATH doesn't exist or is a folder. A file that couldn't be written
    is not an exception: its Result has ok=False and says why in warnings.
    """
    name = os.fspath(path)
    if os.path.isdir(name):
        raise IsADirectoryError(errno.EISDIR, "a folder; use optimize_all()", name)
    results = optimize_all([name], preset=preset, config=config, dry_run=dry_run, **options)
    if not results:
        raise ValueError(f"{name}: not a PNG, JPEG, GIF or SVG file, or a symlink")
    return results[0]


def optimize_all(paths: Iterable[PathLike], *, preset: str | None = None, config: PathLike | None = None,
                 dry_run: bool = False, **options: object) -> list[Result]:
    """Optimize image files, and the images in folders (recursively,
    skipping symlinks, .git, node_modules and .Trash), in parallel. Options
    as for optimize(), plus jobs=N (default: CPU count). Returns a Result
    per image, in the order found.
    """
    settings, jobs = _settings(preset, config, dry_run, options)
    names = [os.fspath(p) for p in paths]
    for name in names:
        if not os.path.lexists(name):
            raise FileNotFoundError(errno.ENOENT, "no such file or directory", name)
    files, _ = find_images(names)
    warn_missing()
    done = dict(process_all(files, settings, jobs))
    return [done[name] or Result(name, 0, 0) for name in files]   # None: an empty file


def _settings(preset: str | None, config: PathLike | None, dry_run: bool,
              options: dict[str, object]) -> tuple[Settings, int]:
    given = validate({k: list(v) if isinstance(v, tuple) else v for k, v in options.items()}, "imgopt")
    cfg = load(Path(config) if config else None) if preset or config else Config(default_path())
    resolved = resolve(cfg, preset, given)
    return resolved.settings(dry_run), resolved.jobs()
