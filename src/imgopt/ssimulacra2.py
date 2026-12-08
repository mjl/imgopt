# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""SSIMULACRA2 perceptual image metric, a numpy/scipy port of the reference
implementation (github.com/cloudinary/ssimulacra2, src/ssimulacra2.cc and
ssimulacra2_main.cc, "SSIMULACRA 2.1"; BSD-licensed, (c) Jon Sneyers,
Cloudinary) including the libjxl pieces it uses (XYB conversion, recursive
Gaussian blur).

Outline: sRGB -> linear RGB -> XYB (rescaled to ~0..1), at 6 scales (2x2 box
downsampling in linear RGB) an SSIM error map and an edge difference map
(ringing/blockiness and blurring) per channel, each pooled with the 1-norm and
the 4-norm, a weighted sum of these 108 values mapped to a 0..100 scale.
"""

# No BLAS (matrix products, np.dot): a BLAS call in progress can deadlock
# with OpenBLAS' fork handler when another thread forks. tools.run doesn't
# fork, but other code might; the products here are tiny anyway.

import math
from collections.abc import Callable, Iterable, Iterator
from functools import cache
from typing import NamedTuple

import numpy as np
from PIL import Image
from scipy.ndimage import correlate1d

__all__ = ["prepare", "score"]

MIN_SIZE = 8
NUM_SCALES = 6
C2 = np.float32(0.0009)
SIGMA = 1.5
# prepare() keeps the reference's side of all scales only up to this many
# pixels, counted once per background (two with alpha): that costs 64 bytes
# each (measured), and files are scored in parallel threads, one per CPU by
# default, so this bounds each at 256 MB. Larger references are recomputed
# on each call, which is ~1.5x slower.
MAX_CACHED_PIXELS = 4_000_000

# libjxl opsin_params.h: absorbance matrix (row major) and bias
_M02, _M00 = 0.078, 0.30
_M12, _M10 = 0.078, 0.23
_M20, _M21 = 0.24342268924547819, 0.20476744424496821
OPSIN = np.array(
    [
        [_M00, 1 - _M02 - _M00, _M02],
        [_M10, 1 - _M12 - _M10, _M12],
        [_M20, _M21, 1 - _M20 - _M21],
    ],
    dtype=np.float32,
)
OPSIN_BIAS = np.float32(0.0037930732552754493)

# ssimulacra2.cc Msssim::Score(); order: channel (X, Y, B), scale, norm (1, 4),
# map (ssim, ringing, blurring)
WEIGHTS = np.array([
    0.0, 0.0007376606707406586, 0.0, 0.0, 0.0007793481682867309, 0.0,
    0.0, 0.0004371155730107379, 0.0, 1.1041726426657346, 0.00066284834129271,
    0.00015231632783718752, 0.0, 0.0016406437456599754, 0.0,
    1.8422455520539298, 11.441172603757666, 0.0, 0.0007989109436015163,
    0.000176816438078653, 0.0, 1.8787594979546387, 10.94906990605142, 0.0,
    0.0007289346991508072, 0.9677937080626833, 0.0, 0.00014003424285435884,
    0.9981766977854967, 0.00031949755934435053, 0.0004550992113792063, 0.0,
    0.0, 0.0013648766163243398, 0.0, 0.0, 0.0, 0.0, 0.0, 7.466890328078848,
    0.0, 17.445833984131262, 0.0006235601634041466, 0.0, 0.0,
    6.683678146179332, 0.00037724407979611296, 1.027889937768264,
    225.20515300849274, 0.0, 0.0, 19.213238186143016, 0.0011401524586618361,
    0.001237755635509985, 176.39317598450694, 0.0, 0.0, 24.43300999870476,
    0.28520802612117757, 0.0004485436923833408, 0.0, 0.0, 0.0,
    34.77906344483772, 44.835625328877896, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 0.0008680556573291698, 0.0, 0.0, 0.0, 0.0, 0.0,
    0.0005313191874358747, 0.0, 0.00016533814161379112, 0.0, 0.0, 0.0, 0.0,
    0.0, 0.0004179171803251336, 0.0017290828234722833, 0.0,
    0.0020827005846636437, 0.0, 0.0, 8.826982764996862, 23.19243343998926,
    0.0, 95.1080498811086, 0.9863978034400682, 0.9834382792465353,
    0.0012286405048278493, 171.2667255897307, 0.9807858872435379, 0.0, 0.0,
    0.0, 0.0005130064588990679, 0.0, 0.00010854057858411537,
])  # fmt: skip

Array = np.ndarray
Scorer = Callable[[Image.Image], float]


class _Scale(NamedTuple):
    """The reference's side of one scale, (3, h, w) each: what doesn't
    depend on the distorted image."""

    xyb: Array
    mu: Array        # blurred
    sigma: Array     # variance: blur(xyb²) - mu²
    detail: Array    # 1 + |xyb - mu|, the edge map's denominator


def score(reference: Image.Image, distorted: Image.Image) -> float:
    """SSIMULACRA2 score of DISTORTED against REFERENCE (100 = identical,
    ~90 visually lossless, 70 medium, 50 low; can be negative).

    Any Pillow mode is accepted; pixel values are taken as sRGB, ICC
    profiles are ignored. Raises ValueError if the sizes differ or the
    images are smaller than 8x8.
    """

    return prepare(reference)(distorted)


def prepare(reference: Image.Image) -> Scorer:
    """A function scoring a distorted image against REFERENCE like score(),
    faster when scoring several: the reference's side is computed once
    (up to MAX_CACHED_PIXELS; beyond that on each call)."""

    # Like ssimulacra2_main.cc: with alpha in the reference, blend both over
    # a dark and a bright background and take the worse score; otherwise a
    # distorted image with alpha is blended over mid gray. Only images that
    # have alpha are blended, in gamma-encoded sRGB (see _to_float).
    bgs = (0.1, 0.9) if reference.has_transparency_data else (0.5,)

    def backgrounds() -> Iterator[tuple[float, list[_Scale]]]:
        ref, alpha = _to_float(reference)
        for bg in bgs:
            yield bg, _prepare(_blend(ref, alpha, bg))

    pixels = reference.width * reference.height * len(bgs)
    cached = list(backgrounds()) if pixels <= MAX_CACHED_PIXELS else None

    def scorer(distorted: Image.Image) -> float:
        if reference.size != distorted.size:
            raise ValueError(f"image size mismatch: {reference.size} vs {distorted.size}")
        if min(reference.size) < MIN_SIZE:
            raise ValueError(f"image too small for SSIMULACRA2: {reference.size}, minimum is 8x8")
        dist, dist_alpha = _to_float(distorted)
        prepared: Iterable[tuple[float, list[_Scale]]] = backgrounds() if cached is None else cached
        return min(_score(scales, _blend(dist, dist_alpha, bg)) for bg, scales in prepared)

    return scorer


def _to_float(img: Image.Image) -> tuple[Array, Array | None]:
    """IMG as planar float32 sRGB (3, h, w) in 0..1 plus alpha (h, w) or None."""

    if img.mode.startswith("I"):  # 16-bit grayscale ("I;16*", or "I" from PNG)
        gray = np.clip(np.asarray(img, dtype=np.float32) / 65535, 0, 1)
        return np.stack([gray] * 3), None
    if img.mode == "F":  # Pillow's convention for float images is 0..255
        gray = np.clip(np.asarray(img, dtype=np.float32) / 255, 0, 1)
        return np.stack([gray] * 3), None
    mode = "RGBA" if img.has_transparency_data else "RGB"
    planes = np.moveaxis(np.asarray(img.convert(mode), dtype=np.float32) / 255, 2, 0)
    return np.ascontiguousarray(planes[:3]), (planes[3] if mode == "RGBA" else None)


def _blend(rgb: Array, alpha: Array | None, bg: float) -> Array:
    return rgb if alpha is None else rgb * alpha + (1 - alpha) * np.float32(bg)


def _prepare(ref: Array) -> list[_Scale]:
    """The reference's side of each scale (fewer than 6 for small images)."""

    lin = _linear(ref)
    scales = []
    for scale in range(NUM_SCALES):
        # The reference checks the size *before* downsampling, so the last
        # scale computed can be smaller than 8x8.
        if min(lin.shape[1:]) < MIN_SIZE:
            break
        if scale:
            lin = _downsample(lin)
        img = _xyb(lin)
        mu = _blur(img)
        sigma = _blur(img * img, noisy=True)
        sigma -= mu * mu
        scales.append(_Scale(img, mu, sigma, 1 + np.abs(img - mu)))
    return scales


def _score(reference: list[_Scale], dist: Array) -> float:
    lin = _linear(dist)
    values = []  # per scale: (3 channels, 2 norms, 3 maps)
    for scale, ref in enumerate(reference):
        if scale:
            lin = _downsample(lin)
        values.append(_scale_values(ref, _xyb(lin)))
    # Weights are consumed in order, so with fewer than 6 scales (small
    # images) the later scales' weights shift onto earlier values: this
    # mirrors the reference.
    flat = np.stack(values, axis=1).ravel()  # channel, scale, norm, map
    total = float((WEIGHTS[: flat.size] * np.abs(flat)).sum()) * 0.9562382616834844
    total = (
        2.326765642916932 * total
        - 0.020884521182843837 * total**2
        + 6.248496625763138e-05 * total**3
    )
    return 100.0 - 10.0 * total**0.6276336467831387 if total > 0 else 100.0


def _linear(srgb: Array) -> Array:
    """sRGB transfer function, via a 16-bit lookup table: exact for 8 and
    16-bit input, 4x faster than the power function."""

    index = srgb * np.float32(65535)
    return _linear_lut()[np.rint(index, out=index).astype(np.uint16)]


@cache
def _linear_lut() -> Array:
    v = np.arange(65536) / 65535
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


def _downsample(img: Array) -> Array:
    """2x2 box filter; odd sizes repeat the last row/column like the reference."""

    _, h, w = img.shape
    img = np.pad(img, ((0, 0), (0, h % 2), (0, w % 2)), mode="edge")
    return (img[:, ::2, ::2] + img[:, 1::2, ::2] + img[:, ::2, 1::2] + img[:, 1::2, 1::2]) * np.float32(0.25)


def _xyb(lin: Array) -> Array:
    """Linear sRGB -> XYB as adjusted by MakePositiveXYB() to get all
    components roughly into 0..1 (planar, (3, h, w))."""

    mixed = sum(OPSIN[:, j, None, None] * lin[j] for j in range(3))   # OPSIN @ lin, without BLAS
    mixed += OPSIN_BIAS
    np.cbrt(np.maximum(mixed, 0, out=mixed), out=mixed)
    mixed -= np.cbrt(OPSIN_BIAS)
    r, g, b = mixed
    y = (r + g) * np.float32(0.5)
    x = (r - g) * np.float32(0.5 * 14)
    x += np.float32(0.42)
    b -= y
    b += np.float32(0.55)
    y += np.float32(0.01)
    return np.stack([x, y, b])


def _scale_values(ref: _Scale, img2: Array) -> Array:
    """The 18 pooled error values of one scale as (channel, norm, map)."""

    img1, mu1, s11 = ref.xyb, ref.mu, ref.sigma
    mu2 = _blur(img2)
    s22, s12 = (_blur(m, noisy=True) for m in (img2 * img2, img1 * img2))
    s22 -= mu2 * mu2
    s12 -= mu1 * mu2
    # SSIM without the luminance denominator (see the reference for the
    # rationale), as an error: 1 - SSIM'
    num_m = 1 - (mu1 - mu2) ** 2
    ssim = np.maximum(1 - num_m * (2 * s12 + C2) / (s11 + s22 + C2), 0)
    # > 0: distorted has edges where the reference is smooth (ringing,
    # blockiness); < 0: the reference has edges that are gone (blurring)
    edge = (1 + np.abs(img2 - mu2)) / ref.detail - 1
    maps = (ssim, np.maximum(edge, 0), np.maximum(-edge, 0))
    return np.array([_norms(m) for m in maps]).transpose(2, 1, 0)


def _norms(m: Array) -> tuple[Array, Array]:
    """Per channel 1-norm and 4-norm of M (3, h, w); sums in float64."""

    m = m.reshape(3, -1)
    m2 = m * m
    return m.mean(axis=1, dtype=np.float64), (m2 * m2).mean(axis=1, dtype=np.float64) ** 0.25


def _blur(img: Array, noisy: bool = False) -> Array:
    """libjxl's FastGaussian() of each plane of IMG (planes, h, w).

    The reference's recursive Gaussian is mathematically a 9-tap FIR filter
    with zero padding, which is used here. But its float32 recursion
    (resonators with poles on the unit circle) accumulates rounding noise
    along each row/column, and that noise inflates the SSIM variances
    blur(x * y) - mu_x * mu_y, which are tiny on smooth content: noise-free
    blurs score large smooth images at high quality up to ~4 points higher
    than the reference. So for NOISY (the second moments; noise in the means
    makes no measurable difference) the vertical pass, whose noise
    dominates, is emulated with the reference's operations and roundings
    (float32 with fused multiply-adds, as on all current x86/ARM SIMD
    targets). The horizontal pass, computed by the reference in blocks of 4
    columns with a different rounding pattern, stays exact: emulating it
    would be ~3x slower for at most ~0.4 points.
    """

    g = _gauss()
    img = correlate1d(img, g.kernel, axis=2, mode="constant")
    if not noisy:
        return correlate1d(img, g.kernel, axis=1, mode="constant")
    planes, h, w = img.shape
    return _vertical(img.transpose(1, 0, 2).reshape(h, -1)).reshape(h, planes, w).transpose(1, 0, 2)


def _vertical(x: Array) -> Array:
    """VerticalStrip() along axis 0 of X (h, columns), vectorized over the
    columns: for each resonator k
    y_k[n] = MulAdd(n2_k, in[n-N-1] + in[n+N-1], NegMulSub(d1_k, y_k[n-1], y_k[n-2]))
    and out[n] = y_1[n] + (y_3[n] + y_5[n]). Fused operations are done in
    float64 and rounded once to float32 (via R32)."""

    g = _gauss()
    n_, (h, m) = g.radius, x.shape
    xp = np.zeros((h + 4 * n_, m), np.float32)  # zero padded by 2N: in[i] is xp[i + 2N]
    xp[2 * n_ : 2 * n_ + h] = x
    out = np.empty((h, m), np.float32)
    ys = [np.zeros((3, m)) for _ in range(3)]  # y[n], y[n-1], y[n-2], rotating
    r32 = np.empty((3, m), np.float32)
    sums = np.empty(m, np.float32)
    for n in range(1 - n_, h):
        np.add(xp[n + n_ - 1], xp[n + 3 * n_ - 1], out=sums)
        y, y1, y2 = ys[n % 3], ys[(n - 1) % 3], ys[(n - 2) % 3]
        np.multiply(g.neg_d1, y1, out=y)
        y -= y2
        r32[...] = y
        np.multiply(g.n2, sums, out=y)
        y += r32
        r32[...] = y
        y[...] = r32
        if n >= 0:
            np.add(r32[1], r32[2], out=out[n])
            out[n] += r32[0]
    return out


class _Gauss(NamedTuple):
    radius: int
    n2: Array  # (3, 1) per resonator (k = 1, 3, 5), float32 values as float64
    neg_d1: Array
    kernel: Array  # equivalent FIR kernel (float32)


@cache
def _gauss(sigma: float = SIGMA) -> _Gauss:
    """CreateRecursiveGaussian() (libjxl gauss_blur.cc): "Recursive
    Implementation of the Gaussian Filter Using Truncated Cosine Functions",
    Charalampidis 2016; equation numbers refer to that paper."""

    radius = round(3.2795 * sigma + 0.2546)  # (57)
    omega = np.pi / (2 * radius) * np.array([1.0, 3.0, 5.0])
    p = np.array([1, -1, 1]) / np.tan(0.5 * omega)  # (37)
    r = np.array([1, -1, 1]) * p * p / np.sin(omega)  # (44)
    rho = np.exp(-0.5 * sigma * sigma * omega * omega) / radius  # (50)
    d13 = p[0] * r[1] - r[0] * p[1]  # (52)
    zeta15 = (p[1] * r[2] - r[1] * p[2]) / d13
    zeta35 = (p[2] * r[0] - r[2] * p[0]) / d13
    a = np.array([p, r, [zeta15, zeta35, 1.0]])  # (56)
    gamma = [1.0, radius * radius - sigma * sigma, zeta15 * rho[0] + zeta35 * rho[1] + rho[2]]  # (55)
    beta = np.linalg.solve(a, gamma)  # (53)
    n2 = -beta * np.cos(omega * (radius + 1))  # (33)
    d1 = -2 * np.cos(omega)
    # The impulse response of the recursion is finite (2N - 1 taps): run it
    # on a unit impulse, in float64, to get the equivalent FIR kernel.
    size = 4 * radius + 1
    impulse = np.zeros(size + 2 * radius)
    impulse[3 * radius + 1] = 1  # in[i] is impulse[i + N + 1]
    y1, y2, response = np.zeros(3), np.zeros(3), np.zeros(size)
    for n in range(size):
        y2, y1 = y1, n2 * (impulse[n] + impulse[n + 2 * radius]) - d1 * y1 - y2
        response[n] = y1.sum()
    kernel = response[radius + 1 : 3 * radius]
    assert math.isclose(kernel.sum(), 1) and np.allclose(kernel, kernel[::-1]), kernel
    f32 = lambda a: a.astype(np.float32).astype(np.float64)[:, None]  # noqa: E731
    return _Gauss(radius, f32(n2), -f32(d1), kernel.astype(np.float32))
