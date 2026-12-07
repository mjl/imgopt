# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""-Q, --perception-quality: instead of a fixed -q, each lossy encode uses
the lowest quality whose decoded result reaches a target SSIMULACRA2 score
against the source.

Every lossy path derives its settings from Settings.quality, so the search
simply runs the existing code again at other qualities: encode() is given
a function producing a file for a Settings, and probes it."""

import dataclasses
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from imgopt import convert
from imgopt.settings import Settings
from imgopt.tools import have, run

if TYPE_CHECKING:
    from PIL.Image import Image

MAX_PROBES = 7   # enough for plain bisection over 0-100
# a result scoring less than this above the target is close enough: probing
# further would save little
CLOSE = 1.0

# Writes the file at the path with the settings; False if it can't (the same
# at any quality, e.g. a JPEG of a transparent image)
Produce = Callable[[Settings, Path], bool]
# A decoded result's score against the reference (ssimulacra2.prepare)
Scorer = Callable[["Image"], float]


@dataclass
class Probe:
    q: int
    path: Path
    size: int
    score: float | None   # None: the result couldn't be decoded


@dataclass
class _Source:
    image: "Image | None"
    scorer: Scorer | None = None   # prepared on first use


class Reference:
    """A job's source image, decoded once for scoring (lazily: only with
    -Q, and only if something lossy is encoded)."""

    def __init__(self, path: Path):
        self.path = path
        self.unscored = ""   # why it can't be scored, once known
        self._sources: dict[bool, _Source] = {}   # by oriented

    def image(self, oriented: bool) -> "Image | None":
        """The source's pixels as stored, or if ORIENTED with a JPEG's EXIF
        rotation applied, as the conversions get them (convert._open).
        None if it can't be scored; unscored says why."""
        return self._source(oriented).image

    def scorer(self, oriented: bool) -> Scorer:
        """Scores a decoded result against image(ORIENTED), which must not
        be None; the reference's side is computed once, for all the job's
        probes (lazily: not if the first probe fails)."""
        source = self._source(oriented)
        if source.scorer is None:
            assert source.image is not None
            source.scorer = _prepare(source.image)
        return source.scorer

    def _source(self, oriented: bool) -> _Source:
        if oriented not in self._sources:
            image, turned = self._decode(oriented)
            self._sources[oriented] = source = _Source(image)
            if not turned:   # the same pixels either way: one image and one prepared scorer
                self._sources[not oriented] = source
        return self._sources[oriented]

    def _decode(self, oriented: bool) -> tuple["Image | None", bool]:
        """The image, and whether ORIENTED makes a difference (a JPEG
        with an EXIF rotation, see convert._open)."""
        from PIL import Image

        try:
            with Image.open(self.path) as im:
                if getattr(im, "n_frames", 1) > 1:   # animated GIF or APNG: frames aren't compared
                    self.unscored = "animated"
                    return None, False
                im.load()
                turned = im.format == "JPEG" and im.getexif().get(0x0112, 1) != 1
                return (convert._open(self.path) if oriented else im.copy()), turned
        except (OSError, ValueError):
            self.unscored = "can't decode"
            return None, False


def encode(produce: Produce, out: Path, s: Settings, ref: Reference, oriented: bool) -> tuple[bool, str]:
    """PRODUCE the file OUT at the lowest quality whose result scores at
    least -Q against REF (ORIENTED: see Reference.image). Returns whether
    OUT was written, and a note for the result: the quality and score, why
    plain -q was used instead, or that -Q wasn't reached (then OUT isn't
    written)."""
    assert s.perception_quality is not None
    plain = dataclasses.replace(s, perception_quality=None)
    if ref.image(oriented) is None:
        return produce(plain, out), f"q{s.quality}, not scored: {ref.unscored}"

    def probe(q: int) -> Probe:
        # each probe in its own folder: the in-place optimizers change their
        # input and use fixed names for their temp files
        work = out.parent / f"{out.stem}.q{q}"
        work.mkdir(exist_ok=True)
        path = work / out.name
        if not produce(dataclasses.replace(plain, quality=q), path):
            raise _Failed
        return Probe(q, path, path.stat().st_size, _measure(ref.scorer(oriented), path, oriented))

    try:
        found = search(s.perception_quality, probe)
    except _Failed:
        return False, ""
    except ValueError:   # from the scorer: too small (< 8x8), or the sizes differ
        return produce(plain, out), f"q{s.quality}, not scored"
    if found is None:
        return False, f"-Q {s.perception_quality} not reached"
    os.replace(found.path, out)
    # exactly 100 only for identical pixels: e.g. pngquant declined and only
    # the lossless steps ran, so the quality says nothing
    return True, "lossless" if found.score == 100 else f"q{found.q} ≈{found.score:.1f}"


class _Failed(Exception):
    """Produce failed: it would at any quality."""


def search(target: int, probe: Callable[[int], Probe]) -> Probe | None:
    """Search the quality 0-100 for the lowest one whose PROBE scores at
    least TARGET, stopping at one within CLOSE of it. The score is assumed to
    rise with the quality, but not relied on: of all probes reaching TARGET,
    the smallest file wins (ties: the lower quality). None if none does; if
    all miss, the last probe is at quality 100."""
    seen: dict[int, Probe] = {}
    lo, hi = 0, 100
    below = above = None   # the closest probes missing and reaching TARGET
    passed: list[bool] = []   # each probe's outcome, in order
    while lo <= hi and len(seen) < MAX_PROBES:
        q = _next(lo, hi, below, above, target, stuck=passed[-2:] in ([True, True], [False, False]))
        p = seen[q] = probe(q)
        passed.append(_passes(p, target))
        if passed[-1]:
            hi, above = q - 1, p
            if p.score is not None and p.score < target + CLOSE:   # always set when it passes
                break
        else:
            lo, below = q + 1, p
    return min((p for p in seen.values() if _passes(p, target)), key=lambda p: (p.size, p.q), default=None)


def _next(lo: int, hi: int, below: Probe | None, above: Probe | None, target: int, stuck: bool) -> int:
    """The quality to probe next, in LO..HI: interpolated between the scores
    of BELOW and ABOVE once both are known, else the middle. Scoring takes
    most of -Q's time and the score is roughly linear in the quality over a
    short range, so this usually needs 3-4 probes instead of 7. After a first
    miss, HI (100) comes next: it ends the search at once if the target can't
    be reached (e.g. a photo as GIF), else anchors the interpolation.
    STUCK (the last two probes on the same side): bisect instead. Where the
    score curve is flat or jumps (lossless at 100), interpolating towards a
    far anchor creeps up a q or two per probe and runs out of probes."""
    if below and not above:
        return hi
    if below and above and below.score is not None and not stuck:
        assert above.score is not None
        q = below.q + (target - below.score) * (above.q - below.q) / (above.score - below.score)
        return min(max(math.ceil(q), lo), hi)
    return (lo + hi) // 2


def _passes(p: Probe, target: int) -> bool:
    return p.score is not None and p.score >= target


def _measure(scorer: Scorer, path: Path, oriented: bool) -> float | None:
    """PATH's SSIMULACRA2 score by SCORER; None if it can't be decoded.
    The scorer's ValueError (sizes) is passed on."""
    try:
        image = _decode(path, oriented)
    except (OSError, ValueError):
        return None
    return scorer(image)


def _decode(path: Path, oriented: bool) -> "Image":
    """The image file PATH decoded; if ORIENTED, turned as a viewer shows it.

    Checked with a rotated JPEG (MacPorts tools, Pillow 13): avifenc stores
    its EXIF orientation as irot/imir (and keeps the EXIF unless stripped),
    which Pillow reports as an EXIF orientation; cwebp only keeps the EXIF;
    cjxl puts it in the JPEG XL header, and djxl applies it to the pixels.
    So: djxl to PNG for JPEG XL (Pillow can't read it), then Pillow and
    exif_transpose for all. Not ORIENTED (the in-place optimizers, which
    never turn pixels): as stored, like the reference."""
    from PIL import Image, ImageOps

    if path.suffix == ".jxl":
        png = path.with_suffix(".decoded.png")
        if not run("djxl", path, png):
            raise OSError(f"djxl failed on {path}")
        path = png
    with Image.open(path) as im:
        im.load()
        return ImageOps.exif_transpose(im) if oriented else im.copy()


def _prepare(reference: "Image") -> Scorer:
    from imgopt.ssimulacra2 import prepare   # numpy, scipy: slow to import, only needed with -Q

    return prepare(reference)


def problem(s: Settings) -> str | None:
    """Why -Q can't be used with S: the scorer can't be loaded, or djxl
    is missing to decode JPEG XL. None if it can (or -Q isn't set)."""
    if s.perception_quality is None:
        return None
    try:
        import imgopt.ssimulacra2  # noqa: F401
    except ImportError as e:
        return f"--perception-quality: SSIMULACRA2 scoring can't be loaded ({e})"
    if "jxl" in (*s.best, *s.also) and not have("djxl"):
        return "--perception-quality with jxl needs djxl to decode JPEG XL (run: imgopt --install-tools)"
    return None
