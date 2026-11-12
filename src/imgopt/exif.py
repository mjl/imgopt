"""EXIF orientation: read it from a JPEG, and give a JPEG an EXIF block that
holds nothing but that tag (so stripped photos still display upright)."""

from pathlib import Path

from PIL import ExifTags, Image, UnidentifiedImageError

ORIENTATION = ExifTags.Base.Orientation
SOI, APP0, APP1, SOS = 0xD8, 0xE0, 0xE1, 0xDA
EXIF_HEADER = b"Exif\0\0"


def jpeg_orientation(path: Path) -> int | None:
    """EXIF orientation (1-8) of the JPEG at PATH, or None if it has none."""
    try:
        with Image.open(path) as im:
            if im.format != "JPEG":
                return None
            value = im.getexif().get(ORIENTATION)
    except (OSError, UnidentifiedImageError, ValueError, SyntaxError):
        return None
    return value if isinstance(value, int) and 1 <= value <= 8 else None


def orientation_exif(orientation: int) -> bytes:
    """An EXIF block (APP1 payload) holding only ORIENTATION."""
    exif = Image.Exif()
    exif[ORIENTATION] = orientation
    return exif.tobytes()


def with_exif(jpeg: bytes, exif: bytes) -> bytes | None:
    """JPEG with its EXIF segments replaced by EXIF, image data untouched.
    None if the segments before the image data can't be parsed."""
    if jpeg[:2] != bytes([0xFF, SOI]):
        return None
    segments: list[bytes] = []
    p = 2
    while True:
        if p + 4 > len(jpeg) or jpeg[p] != 0xFF:
            return None
        marker = jpeg[p + 1]
        if marker == 0xFF:      # fill byte
            p += 1
            continue
        if marker == SOS:
            break
        end = p + 2 + int.from_bytes(jpeg[p + 2:p + 4])
        if end > len(jpeg):
            return None
        if not (marker == APP1 and jpeg[p + 4:p + 10] == EXIF_HEADER):
            segments.append(jpeg[p:end])
        p = end
    app1 = bytes([0xFF, APP1]) + (len(exif) + 2).to_bytes(2) + exif
    at = 1 if segments and segments[0][1] == APP0 else 0   # after JFIF, which must come first
    segments.insert(at, app1)
    return jpeg[:2] + b"".join(segments) + jpeg[p:]


def set_orientation(path: Path, orientation: int) -> bool:
    """Make ORIENTATION the only EXIF data of the JPEG at PATH."""
    data = with_exif(path.read_bytes(), orientation_exif(orientation))
    if data is None:
        return False
    path.write_bytes(data)
    return True
