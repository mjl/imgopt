"""Conversion to AVIF, WebP and JPEG XL."""

from pathlib import Path

from imgopt.settings import Settings
from imgopt.tools import run


def encode(src: Path, src_ext: str, fmt: str, out: Path, s: Settings, *, lossy: bool, keep: bool) -> bool:
    """Encode SRC (of type SRC_EXT) as FMT into OUT, lossless unless LOSSY.
    False if that isn't possible (e.g. JPEG -> AVIF losslessly) or failed.

    For a lossless JPEG -> JXL transcode SRC must already be stripped of
    unwanted metadata: cjxl can't strip it and still allow reconstructing the
    JPEG."""
    speed, effort = (3, 9) if s.max_effort else (6, 7)
    q = s.quality
    match fmt:
        case "avif":
            meta = [] if keep else ["--ignore-exif", "--ignore-xmp"]
            if src_ext == "gif":
                return False
            if lossy:
                ok = run("avifenc", "-q", q, "-s", speed, *meta, src, out)
            elif src_ext == "png":
                ok = run("avifenc", "--lossless", "-s", speed, *meta, src, out)
            else:
                return False
        case "webp" if src_ext == "gif":
            mode = ["-lossy", "-q", q] if lossy else []
            ok = run("gif2webp", *mode, "-m", 6, "-mt", "-quiet", src, "-o", out)
        case "webp":
            if lossy:
                mode = ["-q", q, "-m", 6]
            elif src_ext == "png":
                mode = ["-lossless", "-z", 9]
            else:
                return False
            ok = run("cwebp", *mode, "-mt", "-metadata", "all" if keep else "icc", "-quiet", src, "-o", out)
        case "jxl":
            strip = [] if keep else ["-x", "strip=exif", "-x", "strip=xmp"]
            if src_ext == "jpg":
                mode = ["--lossless_jpeg=0", *strip, "-q", q] if lossy else ["--lossless_jpeg=1"]
            else:
                mode = [*strip, "-q", q] if lossy else [*strip, "-d", 0]
            ok = run("cjxl", *mode, "-e", effort, src, out)
        case _:
            return False
    return ok and out.exists() and out.stat().st_size > 0
