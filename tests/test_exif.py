# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

from conftest import exif_block, jpeg
from PIL import Image

from imgopt.exif import jpeg_orientation, set_orientation


def write(tmp_path, data, name="x.jpg"):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_little_endian(tmp_path):
    assert jpeg_orientation(write(tmp_path, jpeg(6))) == 6


def test_big_endian(tmp_path):
    assert jpeg_orientation(write(tmp_path, jpeg(8, big_endian=True))) == 8


def test_no_exif(tmp_path):
    assert jpeg_orientation(write(tmp_path, jpeg())) is None


def test_not_a_jpeg(tmp_path):
    assert jpeg_orientation(write(tmp_path, b"\x89PNG\r\n\x1a\n" + b"\0" * 100, "x.png")) is None


def test_missing_file(tmp_path):
    assert jpeg_orientation(tmp_path / "nope.jpg") is None


def test_set_orientation_replaces_exif_and_keeps_image(tmp_path):
    original = jpeg(6, make=b"PhoneCam")
    path = write(tmp_path, original)
    assert set_orientation(path, 6)
    with Image.open(path) as im, Image.open(write(tmp_path, original, "o.jpg")) as orig:
        assert dict(im.getexif()) == {0x0112: 6}          # Make is gone
        assert im.tobytes() == orig.tobytes()


def test_set_orientation_adds_exif_after_jfif(tmp_path):
    path = write(tmp_path, jpeg())
    assert set_orientation(path, 3)
    assert jpeg_orientation(path) == 3
    data = path.read_bytes()
    assert -1 < data.find(b"\xff\xe0") < data.find(b"\xff\xe1")    # JFIF must stay first


def test_set_orientation_malformed(tmp_path):
    assert not set_orientation(write(tmp_path, b"not a jpeg"), 6)
    assert not set_orientation(write(tmp_path, jpeg()[:30], "t.jpg"), 6)
    assert not set_orientation(tmp_path / "missing.jpg", 6)


def test_exif_block_helper_is_valid(tmp_path):
    path = write(tmp_path, jpeg(5, make=b"CameraMaker"))
    with Image.open(path) as im:
        assert dict(im.getexif()) == {0x0112: 5, 0x010F: "CameraMaker"}
    assert exif_block(1).startswith(b"Exif\0\0")
