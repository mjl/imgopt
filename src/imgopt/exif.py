# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""EXIF orientation of JPEGs, via exiv2: read it, and make it a file's only
EXIF data (so stripped photos still display upright)."""

from pathlib import Path

import exiv2

ORIENTATION = exiv2.ExifKey("Exif.Image.Orientation")

exiv2.LogMsg.setLevel(exiv2.LogMsg.Level.mute)
exiv2.XmpParser.initialize()   # not thread-safe: must happen before the worker threads


def jpeg_orientation(path: Path) -> int | None:
    """EXIF orientation (1-8) of the JPEG at PATH, or None if it has none."""
    try:
        image = exiv2.ImageFactory.open(str(path))
        if image.imageType() != exiv2.ImageType.jpeg:
            return None
        image.readMetadata()
        exif = image.exifData()
        datum = exif.findKey(ORIENTATION)
        value = None if datum == exif.end() else datum.toInt64()
    except exiv2.Exiv2Error:
        return None
    return value if value is not None and 1 <= value <= 8 else None


def set_orientation(path: Path, orientation: int) -> bool:
    """Make ORIENTATION the only EXIF data of the JPEG at PATH, image data
    untouched."""
    try:
        image = exiv2.ImageFactory.open(str(path))
        image.readMetadata()
        exif = exiv2.ExifData()
        exif[ORIENTATION.key()] = exiv2.UShortValue(orientation)
        image.setExifData(exif)
        image.writeMetadata()
    except exiv2.Exiv2Error:
        return False
    return True
