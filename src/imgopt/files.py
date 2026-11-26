# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Finding images and changing files safely."""

import errno
import os
import shutil
from collections.abc import Callable, Iterator
from enum import Enum
from pathlib import Path

from send2trash import send2trash

from imgopt.report import warn

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg"}
SKIP_DIRS = {".git", "node_modules", ".Trash"}
TMP_SUFFIX = ".imgopt-tmp"


def find_images(roots: list[str]) -> tuple[list[str], bool]:
    """Image files under ROOTS (symlinks not followed, SKIP_DIRS pruned), each
    file once even if reached by two paths or hard links (parallel jobs on
    one file would read it while it is rewritten), and whether all roots
    could be read."""
    files: list[str] = []
    ok = True

    def onerror(e: OSError) -> None:
        nonlocal ok
        warn(f"{e.filename}: {e.strerror}")
        ok = False

    for root in roots:
        if not os.path.lexists(root):
            onerror(FileNotFoundError(errno.ENOENT, "no such file or directory", root))
        elif os.path.basename(os.path.normpath(root)) in SKIP_DIRS:
            continue
        elif os.path.isdir(root):
            files.extend(_walk(root, onerror))
        elif _is_image(root) and not os.path.islink(root):
            files.append(root)
    return _unique(files), ok


def _unique(files: list[str]) -> list[str]:
    seen, unique = set(), []
    for name in files:
        try:
            st = os.stat(name)
        except OSError:
            unique.append(name)    # reported when processed
            continue
        if (st.st_dev, st.st_ino) not in seen:
            seen.add((st.st_dev, st.st_ino))
            unique.append(name)
    return unique


def _walk(root: str, onerror: Callable[[OSError], None]) -> Iterator[str]:
    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            if _is_image(name) and not os.path.islink(path):
                yield path


def _is_image(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


def replace_file(src: Path, dest: Path) -> bool:
    """Replace DEST by a copy of SRC, atomically: written under a temporary
    name next to it, then renamed, so DEST is whole at any moment. Keeps
    DEST's permissions, not its inode (hard links, xattrs); a read-only DEST
    is left alone."""
    if not os.access(dest, os.W_OK):
        return False
    tmp = dest.with_name(dest.name + TMP_SUFFIX)
    try:
        with open(src, "rb") as i, open(tmp, "wb") as o:
            shutil.copyfileobj(i, o)
            o.flush()
            os.fsync(o.fileno())
        shutil.copymode(dest, tmp)
        os.replace(tmp, dest)
        return True
    except OSError:
        tmp.unlink(missing_ok=True)
        return False


class Placed(Enum):
    OK = 0
    EXISTS = 1
    FAILED = 2


def place_new(src: Path, target: Path) -> Placed:
    """Copy SRC to TARGET unless TARGET exists. The name is claimed atomically
    first, so parallel jobs (photo.png and photo.jpg both -> photo.avif) can't
    overwrite each other."""
    try:
        os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    except FileExistsError:
        return Placed.EXISTS
    except OSError:
        return Placed.FAILED
    tmp = target.with_name(target.name + TMP_SUFFIX)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, target)
        return Placed.OK
    except OSError:
        tmp.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        return Placed.FAILED


def new_app_path(app: Path) -> Path:
    """APP with .app added if missing, for a new app bundle (--make-droplet,
    --make-app); raises FileExistsError if that exists."""
    if app.suffix != ".app":
        app = app.with_name(app.name + ".app")
    if os.path.lexists(app):
        raise FileExistsError(f"{app} exists, not overwriting")
    return app


def trash(path: Path) -> bool:
    """Move PATH to the Trash (recoverable, with Finder's "Put Back")."""
    try:
        send2trash(path)
        return True
    except OSError as e:
        warn(f"could not move {path} to the Trash: {e}")
        return False
