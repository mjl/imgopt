# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import io

import numpy as np
import pytest
from PIL import Image, ImageFilter

from imgopt import ssimulacra2
from imgopt.ssimulacra2 import prepare, score


def noise(shape: tuple[int, ...], seed: int) -> np.ndarray:
    """Deterministic uniform noise in 0..1 (an LCG, so not dependent on
    numpy's random number generator implementation)."""

    x = (np.arange(np.prod(shape), dtype=np.uint64) + np.uint64(seed)) * np.uint64(2654435761)
    x = (x ^ (x >> np.uint64(15))) * np.uint64(2246822519) & np.uint64(0xFFFFFFFF)
    return (x ^ (x >> np.uint64(13))).astype(np.float64).reshape(shape) / 2**32 % 1


def photo(w: int = 256, h: int = 192) -> Image.Image:
    """Photo-like: smooth gradients, texture, an edge, some grain."""

    y, x = np.mgrid[0:h, 0:w] / max(w, h)
    r = 0.5 + 0.4 * np.sin(6 * x + 2 * y) * np.cos(3 * y)
    g = 0.3 + 0.5 * x * y + 0.15 * np.sin(40 * x * y)
    b = np.where((x - 0.5) ** 2 + (y - 0.4) ** 2 < 0.05, 0.85, 0.25 + 0.3 * y)
    rgb = np.stack([r, g, b], axis=2) + 0.06 * (noise((h, w, 3), 1) - 0.5)
    return Image.fromarray(np.clip(rgb * 255 + 0.5, 0, 255).astype(np.uint8))


def smooth(w: int = 512, h: int = 384) -> Image.Image:
    """Smooth gradients: where the reference's blur rounding noise matters
    most (a noise-free blur scores this case ~0.45 higher)."""

    y, x = np.mgrid[0:h, 0:w] / max(w, h)
    rgb = np.stack([0.7 - 0.3 * x, 0.5 + 0.2 * y * x, 0.8 - 0.2 * y], axis=2)
    return Image.fromarray(np.clip(rgb * 255 + 0.5, 0, 255).astype(np.uint8))


def graphic(w: int = 200, h: int = 120) -> Image.Image:
    """Flat colors, thin lines, a gradient bar."""

    a = np.full((h, w, 3), 245, np.uint8)
    a[10:50, 10:90] = (200, 40, 40)
    a[60:110, 120:190] = (30, 90, 220)
    a[::7, 100:] = 20
    a[100:115, :] = np.linspace(0, 255, w, dtype=np.uint8)[None, :, None]
    return Image.fromarray(a)


def jpeg(img: Image.Image, quality: int) -> Image.Image:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return Image.open(buf).convert(img.mode)


def with_alpha(img: Image.Image) -> Image.Image:
    w, h = img.size
    y, x = np.mgrid[0:h, 0:w]
    a = np.clip(255 * (1.5 - ((x - w / 2) / (w / 2)) ** 2 - ((y - h / 2) / (h / 2)) ** 2), 0, 255)
    out = img.convert("RGBA")
    out.putalpha(Image.fromarray(a.astype(np.uint8)))
    return out


def gray16(img: Image.Image) -> Image.Image:
    a = np.asarray(img.convert("L"), np.float64) * 257 + 150 * noise(img.size[::-1], 2)
    return Image.fromarray(np.clip(a, 0, 65535).astype(np.uint16))


def quantize16(img: Image.Image, levels: int) -> Image.Image:
    a = np.asarray(img, np.float64)
    step = 65535 / (levels - 1)
    return Image.fromarray((np.round(a / step) * step).astype(np.uint16))


# (reference, distorted, score of the reference tool, ssimulacra2 2.1 built from
# github.com/cloudinary/ssimulacra2, for exactly these images saved as PNG)
CASES = {
    "photo jpeg 30": (photo, lambda: jpeg(photo(), 30), 57.903),
    "photo jpeg 60": (photo, lambda: jpeg(photo(), 60), 71.840),
    "photo jpeg 90": (photo, lambda: jpeg(photo(), 90), 82.061),
    "photo blur": (photo, lambda: photo().filter(ImageFilter.BoxBlur(1)), 79.375),
    "smooth jpeg 95": (smooth, lambda: jpeg(smooth(), 95), 88.761),
    "tiny 9x13 blur": (lambda: photo(9, 13), lambda: photo(9, 13).filter(ImageFilter.BoxBlur(1)), 84.784),
    "graphic jpeg 50": (graphic, lambda: jpeg(graphic(), 50), 70.645),
    "graphic jpeg 85": (graphic, lambda: jpeg(graphic(), 85), 81.976),
    "alpha jpeg 70": (lambda: with_alpha(photo()), lambda: with_alpha(jpeg(photo(), 70)), 77.736),
    "gray16 quantized": (lambda: gray16(photo()), lambda: quantize16(gray16(photo()), 64), 92.490),
}


@pytest.mark.parametrize("name", CASES)
def test_matches_reference(name):
    reference, distorted, expected = CASES[name]
    # the reference's float32 rounding noise is not emulated exactly
    assert score(reference(), distorted()) == pytest.approx(expected, abs=0.3)


@pytest.mark.parametrize("make", [photo, graphic, lambda: with_alpha(photo()), lambda: gray16(photo())])
def test_identical(make):
    assert score(make(), make()) == 100


def test_monotonic():
    scores = [score(photo(), jpeg(photo(), q)) for q in (10, 30, 50, 70, 90)]
    assert scores == sorted(scores)
    assert scores[0] < 50 < scores[-1] < 100


def test_modes():
    rgb = photo()
    assert score(rgb.convert("L"), rgb.convert("L").convert("RGB")) == 100
    assert score(rgb, rgb.convert("RGBA")) == 100
    assert score(rgb, rgb.convert("P", palette=Image.Palette.ADAPTIVE)) < 100


def test_alpha_backgrounds():
    """Like the reference: with alpha in the reference image, both are
    blended over 0.1 and 0.9 gray and the worse score counts; otherwise a
    distorted image with alpha is blended over 0.5 gray."""

    def flat(value: float) -> Image.Image:
        return Image.new("F", (64, 48), value * 255)

    rgb = photo(64, 48)
    transparent = rgb.convert("RGBA")
    transparent.putalpha(0)
    assert score(rgb, transparent) == score(rgb, flat(0.5))
    assert score(transparent, rgb) == min(score(flat(0.1), rgb), score(flat(0.9), rgb))


# reference, distorted images scored against it
PREPARED = {
    "photo": (photo, lambda: [jpeg(photo(), q) for q in (20, 50, 80)] + [photo().filter(ImageFilter.BoxBlur(1))]),
    "alpha": (lambda: with_alpha(photo()), lambda: [with_alpha(jpeg(photo(), q)) for q in (30, 70)] + [photo()]),
    "distorted alpha": (graphic, lambda: [jpeg(graphic(), 50), with_alpha(graphic())]),
    "gray16": (lambda: gray16(photo()), lambda: [quantize16(gray16(photo()), 64), gray16(jpeg(photo(), 60))]),
    "small": (lambda: photo(40, 30), lambda: [jpeg(photo(40, 30), 40), with_alpha(photo(40, 30))]),
    "tiny": (lambda: photo(9, 13), lambda: [photo(9, 13).filter(ImageFilter.BoxBlur(1))]),
}


@pytest.mark.parametrize("name", PREPARED)
def test_prepared_identical(name, monkeypatch):
    """One prepared reference scores each image exactly like a fresh one,
    and like one recomputing the reference's side on each call (beyond
    MAX_CACHED_PIXELS; checked once bit-identical to before prepare())."""

    reference, distorted = PREPARED[name]
    ref, dists = reference(), distorted()
    cached = prepare(ref)
    monkeypatch.setattr(ssimulacra2, "MAX_CACHED_PIXELS", 0)
    uncached = prepare(ref)
    for d in dists:
        assert cached(d) == uncached(d) == prepare(ref)(d)


def test_cache_cap(monkeypatch):
    calls = []
    real = ssimulacra2._prepare
    monkeypatch.setattr(ssimulacra2, "_prepare", lambda ref: calls.append(1) or real(ref))
    rgb, rgba = photo(64, 48), with_alpha(photo(64, 48))
    # pixels count once per background: RGBA (two) needs twice the cap
    for cap, cached in ((2 * 64 * 48, (rgb, rgba)), (2 * 64 * 48 - 1, (rgb,)), (64 * 48 - 1, ())):
        monkeypatch.setattr(ssimulacra2, "MAX_CACHED_PIXELS", cap)
        for ref, per_call in ((rgb, 1), (rgba, 2)):
            f = prepare(ref)
            f(rgb), f(rgb)
            assert len(calls) == (per_call if ref in cached else 2 * per_call), (cap, ref.mode)
            calls.clear()


def test_size_mismatch():
    with pytest.raises(ValueError, match="size"):
        score(photo(64, 64), photo(64, 63))
    scorer = prepare(photo(64, 64))   # raised when scoring
    with pytest.raises(ValueError, match="size"):
        scorer(photo(64, 63))


def test_too_small():
    assert score(photo(8, 8), photo(8, 8)) == 100
    with pytest.raises(ValueError, match="8x8"):
        score(photo(7, 20), photo(7, 20))
    scorer = prepare(photo(7, 20))
    with pytest.raises(ValueError, match="8x8"):
        scorer(photo(7, 20))
