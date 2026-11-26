# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Conversion between formats: to AVIF, WebP and JPEG XL with their
encoders, to PNG, JPEG and GIF through Pillow and the optimizers."""

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, Any

from imgopt import optimizers
from imgopt.optimizers import Best
from imgopt.settings import Settings
from imgopt.tools import Arg, have, run

if TYPE_CHECKING:
    from PIL.Image import Image


def encode(src: Path, src_ext: str, fmt: str, out: Path, s: Settings, *, lossy: bool, keep: bool,
           pixels: bool = False) -> bool:
    """Encode SRC (of type SRC_EXT) as FMT into OUT, lossless unless LOSSY.
    False if that isn't possible (e.g. JPEG -> AVIF losslessly) or failed.
    PIXELS allows lossless AVIF and WebP encodes of a JPEG's decoded pixels;
    they rarely beat the JPEG, but can for graphics saved as JPEG.

    For a lossless JPEG -> JXL transcode SRC must already be stripped of
    unwanted metadata: cjxl can't strip it and still allow reconstructing the
    JPEG. Helper files go in a folder next to OUT."""
    if fmt == src_ext:
        return False
    work = out.with_suffix(".work")
    work.mkdir(exist_ok=True)
    speed, effort = (3, 9) if s.max else (6, 7)
    q = s.quality
    mode: list[Arg]   # the encoder's options
    match fmt:
        case "avif":
            meta = [] if keep else ["--ignore-exif", "--ignore-xmp"]
            if src_ext == "gif":   # avifenc can't read GIF: the first frame as PNG
                frame = work / "frame.png"
                try:
                    _open(src).convert("RGBA").save(frame)
                except (OSError, ValueError):
                    return False
                src = frame
            if lossy:
                ok = run("avifenc", "-q", q, "-s", speed, *meta, src, out)
            elif src_ext in ("png", "gif") or pixels:
                ok = run("avifenc", "--lossless", "-s", speed, *meta, src, out)
            else:
                return False
        case "webp" if src_ext == "gif":
            mode = ["-lossy", "-q", q] if lossy else []
            ok = run("gif2webp", *mode, "-m", 6, "-mt", "-quiet", src, "-o", out)
        case "webp":
            if lossy:
                mode = ["-q", q, "-m", 6]
            elif src_ext == "png" or pixels:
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
        case "png":
            ok = _to_png(src, out, work, s, lossy, keep)
        case "jpg" if lossy:
            ok = _to_jpeg(src, out, work, s, keep)
        case "gif":
            ok = _to_gif(src, out, work, s, lossy)
        case _:
            return False
    return ok and out.exists() and out.stat().st_size > 0


def _open(src: Path) -> "Image":
    """SRC decoded (its first frame), with a JPEG's EXIF rotation applied to
    the pixels: not every viewer honours it in other formats."""
    from PIL import Image, ImageOps  # slow to import, only needed here

    with Image.open(src) as im:
        im.load()
        return ImageOps.exif_transpose(im) if im.format == "JPEG" else im.copy()


def _meta(im: "Image", keep: bool) -> dict[str, Any]:
    """Save options for IM's colour profile, and its EXIF if KEEP."""
    meta = {"icc_profile": im.info.get("icc_profile"), "exif": im.getexif() if keep else None}
    return {k: v for k, v in meta.items() if v}


def _to_png(src: Path, out: Path, work: Path, s: Settings, lossy: bool, keep: bool) -> bool:
    """Lossless (an animated GIF becomes an APNG), then optimized like any
    PNG: with pngquant too if LOSSY."""
    from PIL import Image

    try:
        with Image.open(src) as im:
            animated = getattr(im, "n_frames", 1) > 1
            if animated:
                im.save(out, "PNG", save_all=True)
        if not animated:
            im = _open(src)
            im.save(out, "PNG", **_meta(im, keep))
    except (OSError, ValueError):
        return False
    # metadata is settled already: keep what is there
    optimizers.png(Best(out, out.stat().st_size), work, dataclasses.replace(s, lossy=lossy), True)
    return True


def _to_jpeg(src: Path, out: Path, work: Path, s: Settings, keep: bool) -> bool:
    """Lossy, at -q; not for images with transparent pixels."""
    try:
        im = _open(src)
        if im.convert("RGBA").getchannel("A").getextrema()[0] < 255:   # transparent pixels
            return False
        rgb = im.convert("RGB")
        meta = _meta(im, keep)
        if have("cjpegli"):
            tmp = work / "rgb.png"
            rgb.save(tmp, **meta)
            ok = run("cjpegli", tmp, out, "-q", s.quality)
        else:
            rgb.save(out, "JPEG", quality=s.quality, **meta)
            ok = True
    except (OSError, ValueError):
        return False
    if ok:
        optimizers.jpeg(Best(out, out.stat().st_size), work, dataclasses.replace(s, lossy=False), True)
    return ok


def _to_gif(src: Path, out: Path, work: Path, s: Settings, lossy: bool) -> bool:
    """Lossless if the image has at most 256 colours, no colour profile and
    only fully transparent or opaque pixels (checked by decoding the result);
    else, if LOSSY, reduced to 256 colours with dithering."""
    from PIL import Image

    try:
        im = _open(src)
        if "icc_profile" in im.info and not lossy:   # GIF can't carry it
            return False
        rgba = im.convert("RGBA")
        alpha = rgba.getchannel("A")
        if any(alpha.histogram()[1:255]):
            if not lossy:
                return False
            alpha = alpha.point(lambda v: 255 if v >= 128 else 0)
        clear = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
        rgba = Image.composite(rgba, clear, alpha)   # one colour for all transparent pixels
        rgba.putalpha(alpha)
        transparent = alpha.getextrema()[0] == 0
        rgb = rgba.convert("RGB")
        colours = rgba.getcolors(256)
        opaque = sorted({c[:3] for _, c in colours if c[3] == 255}) if colours else []
        if colours and len(opaque) + transparent <= 256:
            palette = Image.new("P", (1, 1))
            palette.putpalette([v for c in opaque or [(0, 0, 0)] for v in c])   # none: all transparent
            p = rgb.quantize(palette=palette, dither=Image.Dither.NONE)
        elif lossy:
            p = rgb.quantize(256 - transparent, dither=Image.Dither.FLOYDSTEINBERG)
        else:
            return False
        n = max(i for _, i in p.getcolors(256) or [(0, 0)]) + 1   # palette entries in use
        extra = {}
        if transparent:
            p.putpalette((p.getpalette() or [])[:3 * n] + [0, 0, 0])
            p.paste(n, mask=alpha.point(lambda v: 255 - v))
            extra["transparency"] = n
        p.save(out, "GIF", **extra)
        with Image.open(out) as check:
            if not lossy and check.convert("RGBA").tobytes() != rgba.tobytes():
                return False
    except (OSError, ValueError):
        return False
    optimizers.gif(Best(out, out.stat().st_size), work, dataclasses.replace(s, lossy=lossy), True)
    return True
