# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Smoke test with the real tools; skipped where they aren't installed."""

import os
import struct
import subprocess
import zlib
from pathlib import Path

import pytest
from PIL import Image, ImageFilter, ImageOps

from imgopt.cli import main
from imgopt.tools import which

NEEDED = ["oxipng", "jpegtran", "cjpeg", "djpeg", "cwebp", "dwebp", "cjxl", "djxl", "avifenc", "avifdec"]
pytestmark = [
    pytest.mark.real,
    pytest.mark.skipif(not all(which(t) for t in NEEDED), reason="real image tools not installed"),
]

W, H = 256, 192


def pixels() -> bytes:
    return bytes(v for y in range(H) for x in range(W) for v in (x, y, (x * y) % 256))


def png(path: Path) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = pixels()
    raw = b"".join(b"\0" + rows[y * W * 3:(y + 1) * W * 3] for y in range(H))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


def jpg(path: Path) -> None:
    ppm = f"P6 {W} {H} 255\n".encode() + pixels()
    path.write_bytes(subprocess.run([which("cjpeg"), "-quality", "95"], input=ppm,
                                    capture_output=True, check=True).stdout)


DECODERS = {   # suffix -> command decoding {src} to {out}
    ".png": ["cwebp", "-quiet", "{src}", "-o", "{out}.webp"],
    ".jpg": ["djpeg", "-outfile", "{out}.ppm", "{src}"],
    ".webp": ["dwebp", "-quiet", "{src}", "-o", "{out}.png"],
    ".jxl": ["djxl", "{src}", "{out}.png"],
    ".avif": ["avifdec", "{src}", "{out}.png"],
}


def decodes(path: Path, scratch: Path) -> bool:
    tool, *args = DECODERS[path.suffix]
    cmd = [which(tool), *(a.format(src=path, out=scratch / "decoded") for a in args)]
    return subprocess.run(cmd, capture_output=True).returncode == 0


def test_lossless_and_conversion(tmp_path, capsys):
    d = tmp_path / "img"
    d.mkdir()
    png(d / "a.png")
    jpg(d / "b.jpg")
    before = {p.name: p.stat().st_size for p in d.iterdir()}
    assert main(["-b", "all", str(d)]) == 0
    assert "2 files" in capsys.readouterr().out
    for name, size in before.items():
        assert (d / name).stat().st_size < size
    assert len(list(d.iterdir())) > len(before)          # converted copies written
    for path in d.iterdir():
        assert decodes(path, tmp_path), path


def test_lossy_replace(tmp_path, capsys, monkeypatch):
    trash = tmp_path / "Trash"
    trash.mkdir()
    monkeypatch.setattr("imgopt.files.send2trash", lambda path: os.replace(path, trash / Path(path).name))
    d = tmp_path / "img"
    d.mkdir()
    jpg(d / "b.jpg")
    original = (d / "b.jpg").read_bytes()
    assert main(["-l", "-b", "all", "--replace", str(d)]) == 0
    assert not (d / "b.jpg").exists()
    assert (trash / "b.jpg").read_bytes() == original
    (winner,) = d.iterdir()
    assert winner.suffix in (".avif", ".webp", ".jxl")
    assert decodes(winner, tmp_path)


def test_perception_quality(tmp_path, capsys):
    """-Q with the real encoders and scorer, on a rotated JPEG too: every
    copy is scored (the orientations match) and reaches the target."""
    pytest.importorskip("imgopt.ssimulacra2")
    from imgopt.ssimulacra2 import score

    # smooth, with some noise, like a photo: pixels() has a fine colour
    # pattern that lossy WebP can't reach 80 on, even at -q 100
    grey = Image.linear_gradient("L").resize((W, H))
    noise = Image.effect_noise((W, H), 40).filter(ImageFilter.GaussianBlur(1))
    photo = Image.merge("RGB", (Image.blend(grey, noise, 0.3), Image.blend(grey.rotate(90).resize((W, H)), noise, 0.3),
                                Image.radial_gradient("L").resize((W, H))))
    d = tmp_path / "img"
    d.mkdir()
    photo.save(d / "a.png")
    photo.save(d / "b.jpg", quality=95)
    exif = Image.Exif()
    exif[0x0112] = 6
    photo.save(d / "r.jpg", quality=95, exif=exif)   # shown turned

    def decoded(path: Path) -> Image.Image:
        if path.suffix == ".jxl":
            subprocess.run([which("djxl"), path, tmp_path / "d.png"], capture_output=True, check=True)
            path = tmp_path / "d.png"
        with Image.open(path) as im:
            return ImageOps.exif_transpose(im)

    sources = {p.stem: decoded(p) for p in d.iterdir()}
    assert sources["r"].size == (H, W)
    assert main(["-Q", "80", "-a", "avif,webp,jxl", str(d)]) == 0
    out = capsys.readouterr().out
    # in place: each file scored (a PNG usually stays lossless: pngquant can't reach 80)
    assert "not scored" not in out and out.count("≈") + out.count("[lossless]") == 3, out
    for stem, source in sources.items():
        for fmt in ("avif", "webp", "jxl"):
            assert score(source, decoded(d / f"{stem}.{fmt}")) >= 80, (stem, fmt)
