from conftest import jpeg

from imgopt.exif import jpeg_orientation, orientation_from_bytes


def test_little_endian():
    assert orientation_from_bytes(jpeg(6)) == 6


def test_big_endian():
    assert orientation_from_bytes(jpeg(8, big_endian=True)) == 8


def test_no_exif():
    assert orientation_from_bytes(jpeg()) is None


def test_not_a_jpeg():
    assert orientation_from_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 100) is None


def test_truncated_exif():
    assert orientation_from_bytes(jpeg(6)[:40]) is None


def test_missing_file(tmp_path):
    assert jpeg_orientation(tmp_path / "nope.jpg") is None
