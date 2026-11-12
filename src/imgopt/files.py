"""Finding images and changing files safely."""

import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from enum import Enum
from pathlib import Path

from imgopt.report import warn

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg"}
SKIP_DIRS = {".git", "node_modules", ".Trash"}
TMP_SUFFIX = ".imgopt-tmp"
TRASH_TOOL = "/usr/bin/trash"   # macOS 15+


def find_images(roots: list[str]) -> tuple[list[str], bool]:
    """Image files under ROOTS (symlinks not followed, SKIP_DIRS pruned), and
    whether all roots could be read."""
    files: list[str] = []
    ok = True

    def onerror(e: OSError) -> None:
        nonlocal ok
        warn(f"{e.filename}: {e.strerror}")
        ok = False

    for root in roots:
        if not os.path.lexists(root):
            onerror(FileNotFoundError(2, "no such file or directory", root))
        elif os.path.basename(os.path.normpath(root)) in SKIP_DIRS:
            continue
        elif os.path.isdir(root):
            files.extend(_walk(root, onerror))
        elif _is_image(root) and not os.path.islink(root):
            files.append(root)
    return files, ok


def _walk(root: str, onerror: Callable[[OSError], None]) -> Iterator[str]:
    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            if _is_image(name) and not os.path.islink(path):
                yield path


def _is_image(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


def write_in_place(src: Path, dest: Path) -> bool:
    """Overwrite DEST's contents with SRC's, keeping its inode (permissions,
    xattrs, hard links)."""
    try:
        with open(src, "rb") as i, open(dest, "wb") as o:
            shutil.copyfileobj(i, o)
        return True
    except OSError:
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


def trash(path: Path) -> bool:
    """Move PATH to the macOS Trash (recoverable)."""
    if os.access(TRASH_TOOL, os.X_OK):
        if subprocess.run([TRASH_TOOL, str(path)], stderr=subprocess.DEVNULL).returncode == 0:
            return True
    trash_dir = Path.home() / ".Trash"
    if not trash_dir.is_dir():
        warn(f"no Trash folder, keeping {path}")
        return False
    dest = trash_dir / path.name
    if dest.exists():
        dest = trash_dir / f"{path.stem} {time.strftime('%H%M%S')}-{os.getpid()}{path.suffix}"
    try:
        shutil.move(path, dest)
        return True
    except OSError:
        warn(f"could not move {path} to the Trash")
        return False
