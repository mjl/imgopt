# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""The window's custom-drawn views: the banner with its savings ring, the
drop zone, the control cards, and the list's saved bar and status badge.
They draw only with semantic or fixed colours, resolved in drawRect_, so
they follow light and dark mode."""

import math
from collections.abc import Callable

import objc
from AppKit import (
    NSAppearanceNameAqua,
    NSAppearanceNameDarkAqua,
    NSAttributedString,
    NSBackgroundStyleEmphasized,
    NSBezierPath,
    NSBox,
    NSColor,
    NSCompositingOperationSourceIn,
    NSCompositingOperationSourceOver,
    NSCursor,
    NSFont,
    NSFontAttributeName,
    NSFontDescriptorSystemDesignRounded,
    NSFontWeightBold,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
    NSForegroundColorAttributeName,
    NSGradient,
    NSGraphicsContext,
    NSImage,
    NSImageSymbolConfiguration,
    NSLineBreakByTruncatingMiddle,
    NSLineCapStyleRound,
    NSMutableParagraphStyle,
    NSParagraphStyleAttributeName,
    NSRectFillUsingOperation,
    NSStackView,
    NSTextAlignmentCenter,
    NSTextAlignmentLeft,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
)
from Foundation import (
    NSMakeRect,
    NSRunLoop,
    NSRunLoopCommonModes,
    NSTimer,
    NSUserDefaults,
)

from imgopt.gui.runner import MIN_GAIN

# the app icon's blues (icon.py), for the banner
BLUE_LIGHT = (0.33, 0.68, 0.98)
BLUE_DEEP = (0.13, 0.38, 0.80)


def srgb(rgb: tuple[float, float, float], alpha: float = 1.0) -> NSColor:
    return NSColor.colorWithSRGBRed_green_blue_alpha_(*rgb, alpha)


def white(alpha: float = 1.0) -> NSColor:
    return NSColor.colorWithWhite_alpha_(1.0, alpha)


def rounded(size: float, weight: float = NSFontWeightRegular, digits: bool = False) -> NSFont:
    """The system font in its rounded design; DIGITS: monospaced digits, so
    numbers that change don't jiggle."""
    font = (NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight) if digits
            else NSFont.systemFontOfSize_weight_(size, weight))
    descriptor = font.fontDescriptor().fontDescriptorWithDesign_(NSFontDescriptorSystemDesignRounded)
    return NSFont.fontWithDescriptor_size_(descriptor, size) if descriptor else font


def text(s: str, font: NSFont, color: NSColor, align: int = NSTextAlignmentLeft) -> NSAttributedString:
    para = NSMutableParagraphStyle.alloc().init()
    para.setAlignment_(align)
    para.setLineBreakMode_(NSLineBreakByTruncatingMiddle)
    return NSAttributedString.alloc().initWithString_attributes_(
        s, {NSFontAttributeName: font, NSForegroundColorAttributeName: color, NSParagraphStyleAttributeName: para})


def draw_centered_y(s: NSAttributedString, x: float, width: float, mid: float) -> None:
    """Draw S in a box WIDTH wide from X, vertically centred on MID."""
    h = s.size().height
    s.drawInRect_(NSMakeRect(x, mid - h / 2, width, h))


def tinted(image: NSImage, color: NSColor) -> NSImage:
    """IMAGE, a template (black) image such as an SF Symbol, painted COLOR.
    SourceIn, not SourceAtop: a translucent COLOR atop the black would stay
    black."""
    w, h = image.size()

    def paint(rect):
        image.drawInRect_(rect)
        color.set()
        NSRectFillUsingOperation(rect, NSCompositingOperationSourceIn)
        return True

    return NSImage.imageWithSize_flipped_drawingHandler_((w, h), False, paint)


def symbol(name: str, points: float, weight: float = NSFontWeightRegular) -> NSImage | None:
    """SF Symbol NAME (macOS 11+) at POINTS; None if this macOS lacks it."""
    image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if image is None:
        return None
    return image.imageWithSymbolConfiguration_(NSImageSymbolConfiguration.configurationWithPointSize_weight_(points, weight))


def is_dark(view: NSView) -> bool:
    match = view.effectiveAppearance().bestMatchFromAppearancesWithNames_([NSAppearanceNameAqua, NSAppearanceNameDarkAqua])
    return match == NSAppearanceNameDarkAqua


# With a transparent title bar, a mouse down on any view that isn't opaque
# moves the window, so a drag near the bottom edge moved it instead of
# resizing it. Only the banner moves it (Banner.mouseDown_); the window's
# other views, which are mostly transparent, say no.

class Label(NSTextField):
    def mouseDownCanMoveWindow(self):
        return False


class Stack(NSStackView):
    def mouseDownCanMoveWindow(self):
        return False


class Separator(NSBox):
    def mouseDownCanMoveWindow(self):
        return False


class Banner(NSView):
    """The window's top: a gradient in the icon's blues, under the
    transparent title bar, with a field of white squares that shrink from
    left to right, as images do here."""

    # The whole banner moves the window, like a title bar: its labels, logo
    # and ring are decoration, so clicks on them come here, and a drag here
    # drags the window (mouseDownCanMoveWindow alone only works in the
    # title bar's strip)

    def hitTest_(self, point):
        return self if objc.super(Banner, self).hitTest_(point) is not None else None

    def mouseDownCanMoveWindow(self):
        return True

    def mouseDown_(self, event):
        window = self.window()
        if event.clickCount() == 2:   # as a title bar does, per System Settings
            action = NSUserDefaults.standardUserDefaults().stringForKey_("AppleActionOnDoubleClick")
            if action == "Minimize":
                window.performMiniaturize_(None)
            elif action != "None":   # "Maximize", the default
                window.performZoom_(None)
        else:
            window.performWindowDragWithEvent_(event)

    def drawRect_(self, rect):
        b = self.bounds()
        w, h = b.size.width, b.size.height
        dim = 0.55 if is_dark(self) else 1.0   # deeper blue in dark mode
        left = tuple(c * dim for c in BLUE_DEEP)
        right = tuple(c * dim for c in BLUE_LIGHT)
        NSGradient.alloc().initWithStartingColor_endingColor_(srgb(left), srgb(right)).drawInRect_angle_(b, 8)

        x, column = 0.0, 0
        while x < w:
            side = 26 - 22 * (x / w) ** 0.8          # 26 points on the left, 4 on the right
            pitch = side * 1.45
            y, row = (column % 2) * pitch / 2, 0     # every other column offset by half a step
            while y < h:
                n = (column * 73_856_093 ^ row * 19_349_663) & 0xFFFF   # a fixed scatter
                if n % 5:                                                 # some squares missing
                    white(0.025 + (n % 9) * 0.011).set()
                    r = side * 0.22
                    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                        NSMakeRect(x, y, side, side), r, r).fill()
                y += pitch
                row += 1
            x += pitch
            column += 1


class SavingsRing(NSView):
    """A ring filled to the share saved, with the percentage inside. It eases
    to a new value, counting the percentage up."""

    def initWithFrame_(self, frame):
        self = objc.super(SavingsRing, self).initWithFrame_(frame)   # noqa: PLW0642
        if self is None:
            return None
        self.value = 0.0      # shown, 0..1
        self.target = 0.0
        self.empty = True     # nothing done: a dash instead of 0%
        self.timer = None
        return self

    @objc.python_method
    def set_share(self, percent: float | None) -> None:
        """Show PERCENT saved; None: nothing done yet."""
        self.empty = percent is None
        self.target = max(0.0, min(1.0, (percent or 0) / 100))
        if self.timer is None and abs(self.target - self.value) > 1e-4:
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(1 / 60, self, "step:", None, True)
            NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)
        self.setNeedsDisplay_(True)

    def step_(self, timer):
        self.value += (self.target - self.value) * 0.12
        if abs(self.target - self.value) < 0.001:
            self.value = self.target
            timer.invalidate()
            self.timer = None
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        b = self.bounds()
        line = max(6.0, b.size.width * 0.1)
        cx, cy = b.size.width / 2, b.size.height / 2
        radius = min(cx, cy) - line / 2 - 1
        track = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - radius, cy - radius, 2 * radius, 2 * radius))
        track.setLineWidth_(line)
        white(0.22).set()
        track.stroke()
        if self.value > 0.002:
            arc = NSBezierPath.bezierPath()
            arc.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_clockwise_(
                (cx, cy), radius, 90, 90 - 360 * self.value, True)
            arc.setLineWidth_(line)
            arc.setLineCapStyle_(NSLineCapStyleRound)
            white().set()
            arc.stroke()
        label = "–" if self.empty else f"{math.floor(self.value * 100 + 0.5)}%"
        s = text(label, rounded(b.size.width * 0.24, NSFontWeightBold, digits=True), white(), NSTextAlignmentCenter)
        draw_centered_y(s, 0, b.size.width, cy)


class DropZone(NSView):
    """The empty list: a dashed outline to drop on, or click for the Open
    panel. Lights up while files are dragged over the window."""

    def mouseDownCanMoveWindow(self):   # see Label
        return False

    def initWithFrame_(self, frame):
        self = objc.super(DropZone, self).initWithFrame_(frame)   # noqa: PLW0642
        if self is None:
            return None
        self.highlighted = False
        self.on_click: Callable[[], None] | None = None
        self.subtitle = ""
        return self

    @objc.python_method
    def set_highlighted(self, on: bool) -> None:
        if on != self.highlighted:
            self.highlighted = on
            self.setNeedsDisplay_(True)

    def acceptsFirstMouse_(self, event):   # a click works in an inactive window too
        return True

    def mouseDown_(self, event):   # keep the click: mouseUp_ acts on it
        pass

    def mouseUp_(self, event):
        if self.on_click:
            self.on_click()

    def resetCursorRects(self):
        self.addCursorRect_cursor_(self.bounds(), NSCursor.pointingHandCursor())

    def drawRect_(self, rect):
        b = self.bounds()
        w, h = b.size.width, b.size.height
        accent = NSColor.controlAccentColor()
        outline = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(2, 2, w - 4, h - 4), 22, 22)
        if self.highlighted:
            accent.colorWithAlphaComponent_(0.10).set()
            outline.fill()
        outline.setLineWidth_(3 if self.highlighted else 2)
        outline.setLineDash_count_phase_([10, 7], 2, 0)
        (accent if self.highlighted else NSColor.tertiaryLabelColor()).set()
        outline.stroke()

        title = text("Drop images or folders here", NSFont.systemFontOfSize_weight_(26, NSFontWeightSemibold),
                     NSColor.labelColor(), NSTextAlignmentCenter)
        sub = text(self.subtitle, NSFont.systemFontOfSize_(16), NSColor.secondaryLabelColor(), NSTextAlignmentCenter)
        image = symbol("photo.stack" if not self.highlighted else "arrow.down.circle.fill", 64)
        th, sh = title.size().height, sub.size().height
        ih = image.size().height if image else 0
        gap1, gap2 = 22, 8
        top = (h + ih + gap1 + th + gap2 + sh) / 2   # the block, centred
        if image:
            iw = image.size().width
            tinted(image, accent if self.highlighted else NSColor.secondaryLabelColor()).drawInRect_(
                NSMakeRect((w - iw) / 2, top - ih, iw, ih))
        title.drawInRect_(NSMakeRect(0, top - ih - gap1 - th, w, th))
        sub.drawInRect_(NSMakeRect(0, top - ih - gap1 - th - gap2 - sh, w, sh))


class Card(NSView):
    """A rounded panel the controls are grouped on."""

    def mouseDownCanMoveWindow(self):   # see Label
        return False

    def drawRect_(self, rect):
        b = self.bounds()
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0.5, 0.5, b.size.width - 1, b.size.height - 1), 14, 14)
        NSColor.controlBackgroundColor().set()
        path.fill()
        NSColor.separatorColor().set()
        path.setLineWidth_(1)
        path.stroke()


class CellDrawing(NSView):
    """Base of the views drawn in list cells: a SCALE for the list's zoom,
    and white drawing on a selected row's accent colour."""

    def mouseDownCanMoveWindow(self):   # see Label
        return False

    def initWithFrame_(self, frame):
        self = objc.super(CellDrawing, self).initWithFrame_(frame)   # noqa: PLW0642
        if self is None:
            return None
        self.scale = 1.0
        self.emphasized = False
        return self

    @objc.python_method
    def set_emphasized(self, style: int) -> None:
        self.emphasized = style == NSBackgroundStyleEmphasized
        self.setNeedsDisplay_(True)


class SavedBar(CellDrawing):
    """A bar filled to the share saved, with the percentage after it."""

    def initWithFrame_(self, frame):
        self = objc.super(SavedBar, self).initWithFrame_(frame)   # noqa: PLW0642
        if self is None:
            return None
        self.share: float | None = None   # percent; None: not done
        self.color = NSColor.systemGreenColor()
        return self

    def drawRect_(self, rect):
        if self.share is None:
            return
        b = self.bounds()
        s = self.scale
        w, mid = b.size.width, b.size.height / 2
        label_w = 62 * s
        bar_w = max(0.0, w - label_w - 8 * s)
        bar_h = 8 * s
        if bar_w > 10:
            track = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(2, mid - bar_h / 2, bar_w, bar_h), bar_h / 2, bar_h / 2)
            (white(0.3) if self.emphasized else NSColor.quaternaryLabelColor()).set()
            track.fill()
            fill = max(0.0, min(1.0, self.share / 100)) * bar_w
            if self.share >= MIN_GAIN:
                bar = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(2, mid - bar_h / 2, max(fill, bar_h), bar_h), bar_h / 2, bar_h / 2)
                (white() if self.emphasized else self.color).set()
                bar.fill()
        label = "–" if self.share <= 0 else f"{self.share:.1f}%"
        if self.emphasized:
            color = white()
        else:   # no gain: in grey
            color = NSColor.labelColor() if self.share >= MIN_GAIN else NSColor.secondaryLabelColor()
        s_text = text(label, NSFont.monospacedDigitSystemFontOfSize_weight_(14 * s, NSFontWeightSemibold),
                      color, NSTextAlignmentRight)
        draw_centered_y(s_text, w - label_w, label_w - 2, mid)


class StatusBadge(CellDrawing):
    """A coloured pill with the status and the detail after it, and more
    detail on a second line below."""

    def initWithFrame_(self, frame):
        self = objc.super(StatusBadge, self).initWithFrame_(frame)   # noqa: PLW0642
        if self is None:
            return None
        self.label = ""
        self.icon = ""     # an SF Symbol in the pill, before the label
        self.detail = ""
        self.more: list[tuple[str, str]] = []   # (SF Symbol, text) pieces
        self.color = NSColor.secondaryLabelColor()
        self.lead = 0.0   # room left for a spinner before the detail
        return self

    @objc.python_method
    def pill_width(self) -> float:
        label, icon = self._pill()
        return label.size().width + self._icon_width(icon) + 2 * 10 * self.scale

    @objc.python_method
    def _font2(self) -> NSFont:
        return NSFont.systemFontOfSize_(12 * self.scale)

    @objc.python_method
    def _gap(self) -> float:   # between the lines
        return 3 * self.scale

    @objc.python_method
    def _height2(self) -> float:
        return text("Ag", self._font2(), NSColor.labelColor()).size().height if self.more else 0.0

    @objc.python_method
    def first_mid(self) -> float:
        """The first line's middle: the cell's, or higher with a second line."""
        h = self.bounds().size.height
        return h / 2 + ((self._height2() + self._gap()) / 2 if self.more else 0)

    @objc.python_method
    def _icon_width(self, icon: NSImage | None) -> float:
        return icon.size().width + 5 * self.scale if icon is not None else 0.0

    @objc.python_method
    def _pill(self) -> tuple[NSAttributedString, NSImage | None]:
        color = white() if self.emphasized else self.color
        label = text(self.label, NSFont.systemFontOfSize_weight_(12.5 * self.scale, NSFontWeightSemibold), color)
        icon = symbol(self.icon, 11.5 * self.scale, NSFontWeightSemibold) if self.icon else None
        return label, None if icon is None else tinted(icon, color)

    def drawRect_(self, rect):
        b = self.bounds()
        s, w = self.scale, b.size.width
        label, icon = self._pill()
        pw, ph = self.pill_width(), label.size().height + 6 * s
        color2 = white(0.75) if self.emphasized else NSColor.secondaryLabelColor()
        more = [(symbol(name, 11 * s), text(t, self._font2(), color2)) for name, t in self.more]
        gap, mh = self._gap(), self._height2()
        mid = self.first_mid()
        pill = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(2, mid - ph / 2, pw, ph), ph / 2, ph / 2)
        (white(0.25) if self.emphasized else self.color.colorWithAlphaComponent_(0.16)).set()
        pill.fill()
        if icon is not None:
            iw, ih = icon.size()
            icon.drawInRect_(NSMakeRect(2 + 10 * s, mid - ih / 2, iw, ih))
        draw_centered_y(label, 2 + 10 * s + self._icon_width(icon), pw, mid)
        if self.detail:
            x = 2 + pw + 8 * s + self.lead
            color = white() if self.emphasized else NSColor.labelColor()
            draw_centered_y(text(self.detail, NSFont.systemFontOfSize_weight_(13.5 * s, NSFontWeightMedium), color),
                            x, w - x, mid)
        mid2, x = mid - ph / 2 - gap - mh / 2, 4 * s
        for icon, t in more:   # icon, text; icon, text...
            if icon is not None:
                iw, ih = icon.size()
                tinted(icon, color2).drawInRect_(NSMakeRect(x, mid2 - ih / 2, iw, ih))
                x += iw + 4 * s
            tw = min(t.size().width, max(0.0, w - x))
            draw_centered_y(t, x, tw, mid2)
            x += tw + 12 * s
            if x >= w:
                break


class Thumb(CellDrawing):
    """A file's thumbnail, fitted into a rounded tile, so that a wide logo
    or a white image still shows."""

    def initWithFrame_(self, frame):
        self = objc.super(Thumb, self).initWithFrame_(frame)   # noqa: PLW0642
        if self is None:
            return None
        self.image: NSImage | None = None
        return self

    def drawRect_(self, rect):
        b = self.bounds()
        r = 7 * self.scale
        tile = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, r, r)
        NSColor.quaternaryLabelColor().colorWithAlphaComponent_(0.08).set()
        tile.fill()
        if self.image is None:
            return
        iw, ih = self.image.size()
        if not iw or not ih:
            return
        pad = 3 * self.scale
        fit = min((b.size.width - 2 * pad) / iw, (b.size.height - 2 * pad) / ih)
        w, h = iw * fit, ih * fit
        NSGraphicsContext.saveGraphicsState()
        tile.addClip()
        self.image.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
            NSMakeRect((b.size.width - w) / 2, (b.size.height - h) / 2, w, h),
            ((0, 0), (0, 0)), NSCompositingOperationSourceOver, 1.0, True, None)
        NSGraphicsContext.restoreGraphicsState()
