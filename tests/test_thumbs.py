# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import io

from PIL import Image

from imgopt.gui.thumbs import Thumbnails, make


def test_make(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGB", (800, 400), (10, 200, 30)).save(path)
    with Image.open(io.BytesIO(make(str(path), 100))) as im:
        assert im.format == "PNG" and im.size == (100, 50)


def test_make_exif_orientation(tmp_path):
    path = tmp_path / "a.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6   # rotate 90°: shown portrait
    Image.new("RGB", (400, 200)).save(path, exif=exif)
    with Image.open(io.BytesIO(make(str(path), 100))) as im:
        assert im.size == (50, 100)


def test_make_unreadable(tmp_path):
    path = tmp_path / "a.svg"
    path.write_text("<svg/>")
    assert make(str(path)) is None
    assert make(str(tmp_path / "missing.png")) is None


def test_thumbnails(tmp_path):
    path = str(tmp_path / "a.png")
    Image.new("RGB", (10, 10)).save(path)
    thumbs = Thumbnails()
    assert thumbs.get(path) == (False, None)
    thumbs.wait()
    assert thumbs.poll() == [path]
    assert thumbs.poll() == []
    made, data = thumbs.get(path)
    assert made and data and data.startswith(b"\x89PNG")
