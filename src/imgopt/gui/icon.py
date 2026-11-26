# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""The app icon, drawn with AppKit: a blue rounded square with a white photo
symbol. Used for the window's Dock icon and alerts (window.py), and as .icns
for the app made by --make-app (launcher.py)."""

import subprocess
import tempfile
from pathlib import Path

from AppKit import (
    NSBezierPath,
    NSBitmapImageFileTypePNG,
    NSBitmapImageRep,
    NSColor,
    NSCompositingOperationSourceAtop,
    NSDeviceRGBColorSpace,
    NSFontWeightSemibold,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSImageSymbolConfiguration,
    NSRectFillUsingOperation,
)
from Foundation import NSMakeRect

SYMBOL = "photo.on.rectangle.angled"   # SF Symbols, macOS 11+


def draw(size: float) -> None:
    """Draw the icon into the current graphics context, SIZE points square.
    The proportions follow Apple's icon grid: the body is 824 of 1024."""
    inset = size * 100 / 1024
    body = NSMakeRect(inset, inset, size - 2 * inset, size - 2 * inset)
    radius = body.size.width * 0.225
    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(body, radius, radius)
    top = NSColor.colorWithSRGBRed_green_blue_alpha_(0.33, 0.68, 0.98, 1)
    bottom = NSColor.colorWithSRGBRed_green_blue_alpha_(0.13, 0.38, 0.80, 1)
    NSGradient.alloc().initWithStartingColor_endingColor_(bottom, top).drawInBezierPath_angle_(path, 90)

    symbol = NSImage.imageWithSystemSymbolName_accessibilityDescription_(SYMBOL, None)
    if symbol is None:
        return
    config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size * 0.4, NSFontWeightSemibold)
    symbol = symbol.imageWithSymbolConfiguration_(config)
    w, h = symbol.size()
    scale = min(body.size.width * 0.58 / w, body.size.height * 0.58 / h)
    w, h = w * scale, h * scale
    rect = NSMakeRect((size - w) / 2, (size - h) / 2, w, h)

    def white(dest):   # the symbol is a template (black); paint it white
        symbol.drawInRect_(dest)
        NSColor.whiteColor().set()
        NSRectFillUsingOperation(dest, NSCompositingOperationSourceAtop)
        return True

    NSImage.imageWithSize_flipped_drawingHandler_((w, h), False, white).drawInRect_(rect)


def image(size: float = 512) -> NSImage:
    """The icon as an NSImage, drawn at whatever resolution it is shown."""
    def handler(rect):
        draw(rect.size.width)
        return True
    return NSImage.imageWithSize_flipped_drawingHandler_((size, size), False, handler)


def png(pixels: int) -> bytes:
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, pixels, pixels, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
    NSGraphicsContext.saveGraphicsState()
    try:
        NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
        draw(pixels)
    finally:
        NSGraphicsContext.restoreGraphicsState()
    return bytes(rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}))


def write_icns(path: Path) -> None:
    """Write the icon as an .icns file (with iconutil). Raises OSError."""
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "icon.iconset"
        iconset.mkdir()
        for points in (16, 32, 128, 256, 512):
            (iconset / f"icon_{points}x{points}.png").write_bytes(png(points))
            (iconset / f"icon_{points}x{points}@2x.png").write_bytes(png(points * 2))
        proc = subprocess.run(["/usr/bin/iconutil", "-c", "icns", "-o", str(path), str(iconset)],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise OSError(f"iconutil failed: {proc.stderr.strip()}")
