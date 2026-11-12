"""Just enough EXIF parsing to find a JPEG's orientation tag."""

import struct
from pathlib import Path

ORIENTATION_TAG = 0x0112
SOS, EOI, APP1 = 0xDA, 0xD9, 0xE1
HEAD_BYTES = 128 * 1024   # EXIF sits in the first segments


def jpeg_orientation(path: Path) -> int | None:
    """EXIF orientation (1-8) of the JPEG at PATH, or None if it has none."""
    try:
        with open(path, "rb") as f:
            return orientation_from_bytes(f.read(HEAD_BYTES))
    except OSError:
        return None


def orientation_from_bytes(data: bytes) -> int | None:
    if data[:2] != b"\xff\xd8":
        return None
    p = 2
    while p + 4 <= len(data) and data[p] == 0xFF:
        marker = data[p + 1]
        if marker == 0xFF:            # fill byte
            p += 1
            continue
        if marker in (SOS, EOI):      # image data starts: no EXIF
            return None
        length = int.from_bytes(data[p + 2:p + 4])
        if marker == APP1 and data[p + 4:p + 10] == b"Exif\0\0":
            return _tiff_orientation(data[p + 10:p + 2 + length])
        p += 2 + length
    return None


def _tiff_orientation(tiff: bytes) -> int | None:
    order = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if order is None:
        return None
    try:
        (ifd,) = struct.unpack_from(order + "I", tiff, 4)
        (count,) = struct.unpack_from(order + "H", tiff, ifd)
        for i in range(count):
            entry = ifd + 2 + 12 * i
            (tag,) = struct.unpack_from(order + "H", tiff, entry)
            if tag == ORIENTATION_TAG:
                return struct.unpack_from(order + "H", tiff, entry + 8)[0]
    except struct.error:
        pass
    return None
