from conftest import exif_block, jpeg
from PIL import Image

from imgopt.exif import jpeg_orientation, orientation_exif, set_orientation, with_exif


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


def test_with_exif_replaces_exif_and_keeps_image(tmp_path):
    original = jpeg(6, make=b"PhoneCam")
    data = with_exif(original, orientation_exif(6))
    path = write(tmp_path, data)
    with Image.open(path) as im:
        assert dict(im.getexif()) == {0x0112: 6}          # Make is gone
        assert im.tobytes() == Image.open(write(tmp_path, original, "o.jpg")).tobytes()


def test_with_exif_adds_exif_after_jfif(tmp_path):
    path = write(tmp_path, jpeg())
    assert path.read_bytes().find(b"\xff\xe0") > 0
    assert set_orientation(path, 3)
    assert jpeg_orientation(path) == 3
    data = path.read_bytes()
    assert data.find(b"\xff\xe0") < data.find(b"\xff\xe1")    # JFIF must stay first


def test_with_exif_malformed():
    assert with_exif(b"not a jpeg", orientation_exif(6)) is None
    assert with_exif(jpeg()[:30], orientation_exif(6)) is None


def test_exif_block_helper_is_valid(tmp_path):
    path = write(tmp_path, jpeg(5, make=b"CameraMaker"))
    with Image.open(path) as im:
        assert dict(im.getexif()) == {0x0112: 5, 0x010F: "CameraMaker"}
    assert exif_block(1).startswith(b"Exif\0\0")
