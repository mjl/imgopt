# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""In-place optimization: run each tool, keep the smallest result."""

import os
from collections.abc import Callable
from pathlib import Path

import mozjpeg_lossless_optimization as mozjpeg

from imgopt.settings import Settings
from imgopt.tools import have, run


class Best:
    """The smallest version of a file found so far, at PATH."""

    def __init__(self, path: Path, size: int):
        self.path = path
        self.size = size

    def refresh(self) -> None:
        """Re-read the size after BEST was changed in place."""
        self.size = self.path.stat().st_size

    def consider(self, candidate: Path, ok: bool = True) -> None:
        """Make CANDIDATE the best if its tool succeeded (OK) and it is
        non-empty and smaller."""
        if not ok:
            return
        try:
            size = candidate.stat().st_size
        except OSError:
            return
        if 0 < size < self.size:
            os.replace(candidate, self.path)
            self.size = size


Optimizer = Callable[[Best, Path, Settings, bool], None]


def png(best: Best, tmp: Path, s: Settings, keep: bool) -> None:
    if s.lossy:
        out = tmp / "q.png"
        qmin = max(s.quality - 20, 0)
        strip = [] if keep else ["--strip"]
        best.consider(out, run("pngquant", f"--quality={qmin}-{s.quality}", "--speed", "1", *strip,
                               "--skip-if-larger", "--force", "--output", out, "--", best.path))
    out = tmp / "o.png"
    args = ["-o", "max", "--zopfli"] if s.max else ["-o", "4"]
    if not keep:
        args += ["--strip", "safe"]
    best.consider(out, run("oxipng", *args, "--alpha", "-q", "--out", out, best.path))


def jpeg(best: Best, tmp: Path, s: Settings, keep: bool) -> None:
    # default: strip EXIF etc., keep the colour profile
    copy = "all" if keep else "icc"
    strip = [] if keep else ["--strip-com", "--strip-exif", "--strip-iptc", "--strip-xmp"]
    if s.lossy:
        out = tmp / "l.jpg"
        if have("cjpegli") and run("cjpegli", best.path, out, "-q", s.quality):
            best.consider(out)
        else:
            best.consider(out, run("jpegoptim", "-q", f"--max={s.quality}", *strip, "--stdout",
                                   best.path, stdout=out))
    if have("jpegtran"):
        for name, mode in (("p.jpg", ["-progressive"]), ("b.jpg", [])):
            out = tmp / name
            best.consider(out, run("jpegtran", "-copy", copy, "-optimize", *mode, "-outfile", out,
                                   best.path))
    # mozjpeg's lossless optimization: usually 1-2% smaller than jpegtran's,
    # but slower; both run and the smaller result is kept
    if (data := mozjpeg_optimize(best.path.read_bytes(), keep)) is not None:
        out = tmp / "m.jpg"
        out.write_bytes(data)
        best.consider(out)


def mozjpeg_optimize(jpeg: bytes, keep: bool) -> bytes | None:
    """Losslessly optimized JPEG, with all metadata if KEEP, else only the
    colour profile. None if mozjpeg can't read it."""
    markers = mozjpeg.COPY_MARKERS.ALL if keep else mozjpeg.COPY_MARKERS.ICC
    try:
        return mozjpeg.optimize(jpeg, markers)
    except ValueError:
        return None


def gif(best: Best, tmp: Path, s: Settings, keep: bool) -> None:
    args = ["-O3", "--careful", "--no-warnings", "--same-delay", "--same-loopcount"]
    if not keep:
        args += ["--no-comments", "--no-names"]
    if s.lossy:
        args.append(f"--lossy={(100 - s.quality) * 2}")
    out = tmp / "g.gif"
    best.consider(out, run("gifsicle", *args, "-o", out, best.path))


def svg(best: Best, tmp: Path, s: Settings, keep: bool) -> None:
    out = tmp / "s.svg"
    best.consider(out, run("svgo", "--multipass", "--quiet", "-i", best.path, "-o", out))


OPTIMIZERS: dict[str, Optimizer] = {"png": png, "jpg": jpeg, "gif": gif, "svg": svg}
