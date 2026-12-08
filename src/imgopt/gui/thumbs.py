# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Thumbnails for the window's list, without AppKit: made with Pillow in
background threads (a large PNG takes a while to decode), as PNG bytes the
window turns into images. Formats Pillow can't read (SVG) get None; the
window shows the file's Finder icon for those."""

import io
import threading
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageOps

# Pixels on the long side: the list shows thumbnails up to about 70 points
# (at its largest zoom), at 2x on Retina screens
SIZE = 160


def make(path: str, size: int = SIZE) -> bytes | None:
    """PATH as a PNG thumbnail at most SIZE pixels square, upright per its
    EXIF orientation; None if Pillow can't read it."""
    try:
        with Image.open(path) as im:
            im.draft("RGB", (size, size))   # JPEG: decode at a fraction of the size
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA")
            buf = io.BytesIO()
            im.save(buf, "PNG")
            return buf.getvalue()
    except Exception:   # noqa: BLE001 (any unreadable file just gets the icon)
        return None


class Thumbnails:
    """A cache of thumbnails by path. get() returns what is there and starts
    making what isn't; poll() says which have been made since."""

    def __init__(self, workers: int = 2) -> None:
        self._cache: dict[str, bytes | None] = {}
        self._pending: set[str] = set()
        self._ready: list[str] = []
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="imgopt-thumb")

    def get(self, path: str) -> tuple[bool, bytes | None]:
        """Whether PATH's thumbnail is made, and the thumbnail (None: none
        possible)."""
        with self._lock:
            if path in self._cache:
                return True, self._cache[path]
            if path not in self._pending:
                self._pending.add(path)
                self._pool.submit(self._make, path)
        return False, None

    def poll(self) -> list[str]:
        """The paths whose thumbnails were made since the last call."""
        with self._lock:
            ready, self._ready = self._ready, []
        return ready

    def wait(self) -> None:
        """Wait for the thumbnails being made (for tests)."""
        pool, self._pool = self._pool, ThreadPoolExecutor(2, thread_name_prefix="imgopt-thumb")
        pool.shutdown(wait=True)

    def _make(self, path: str) -> None:
        data = make(path)
        with self._lock:
            self._cache[path] = data
            self._pending.discard(path)
            self._ready.append(path)
