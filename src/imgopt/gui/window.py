# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""The app window: drop images and folders on it, or on the Dock icon, to
optimize them; a table shows each file's sizes and result as it finishes.

    python -m imgopt.gui [FILE|DIR ...]
    imgopt --make-app ~/Applications/imgopt     # an app that runs this

The work happens in runner.Runner; this module is only the AppKit side.
"""

import os
import signal
import sys
import time
from collections.abc import Callable
from typing import Any, NamedTuple

import objc
from AppKit import (
    NSAlert,
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSAttributedString,
    NSBackingStoreBuffered,
    NSBox,
    NSBoxSeparator,
    NSButton,
    NSColor,
    NSControlSizeLarge,
    NSControlSizeSmall,
    NSDragOperationCopy,
    NSDragOperationNone,
    NSEventModifierFlagCommand,
    NSEventModifierFlagOption,
    NSFont,
    NSFontAttributeName,
    NSFontWeightBold,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSFontWeightSemibold,
    NSForegroundColorAttributeName,
    NSImage,
    NSImageLeading,
    NSImageView,
    NSInformationalRequest,
    NSKernAttributeName,
    NSLayoutAttributeCenterY,
    NSLayoutAttributeLeading,
    NSLayoutAttributeTop,
    NSLayoutAttributeTrailing,
    NSLayoutConstraint,
    NSLineBreakByTruncatingMiddle,
    NSMenu,
    NSMenuItem,
    NSModalResponseOK,
    NSOpenPanel,
    NSPasteboardTypeFileURL,
    NSPasteboardURLReadingFileURLsOnlyKey,
    NSPopUpButton,
    NSProgressIndicator,
    NSProgressIndicatorStyleBar,
    NSProgressIndicatorStyleSpinning,
    NSScrollView,
    NSSegmentDistributionFillEqually,
    NSSegmentedControl,
    NSSegmentSwitchTrackingSelectAny,
    NSSlider,
    NSStackView,
    NSStackViewDistributionFill,
    NSTableCellView,
    NSTableColumn,
    NSTableView,
    NSTableViewDropOn,
    NSTableViewFirstColumnOnlyAutoresizingStyle,
    NSTableViewGridNone,
    NSTableViewStyleInset,
    NSTerminateLater,
    NSTerminateNow,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskFullSizeContentView,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable,
    NSWindowStyleMaskTitled,
    NSWindowTitleHidden,
    NSWorkspace,
)
from Foundation import (
    NSURL,
    NSBundle,
    NSMakeRect,
    NSMutableIndexSet,
    NSObject,
    NSRunLoop,
    NSRunLoopCommonModes,
    NSSortDescriptor,
    NSTimer,
    NSUserDefaults,
)
from PyObjCTools import AppHelper, MachSignals

from imgopt import __version__
from imgopt.files import IMAGE_EXTS
from imgopt.gui import icon
from imgopt.gui.runner import (
    Info,
    Kind,
    Row,
    Runner,
    State,
    Totals,
    preset_values,
    presets,
    run_options,
    size_text,
)
from imgopt.gui.thumbs import Thumbnails
from imgopt.gui.views import (
    Banner,
    Card,
    DropZone,
    Label,
    SavedBar,
    SavingsRing,
    Separator,
    Stack,
    StatusBadge,
    Thumb,
    rounded,
    symbol,
    white,
)
from imgopt.settings import FORMATS

NAME = "imgopt"
NO_PRESET = "No preset"
# The quality modes, in place of a Lossy checkbox: lossless, or lossy with
# the slider setting -q or -Q
LOSSLESS, ENCODER, VISUAL = "Lossless", "Encoder quality", "Visual quality"
RANGES = {ENCODER: (0, 100), VISUAL: (30, 95)}
MODE_TIPS = {
    LOSSLESS: "Only lossless compression, also for conversions",
    ENCODER: "Lossy: the slider sets the encoder quality",
    VISUAL: "Lossy: the slider sets the target SSIMULACRA2 score: 90 visually lossless, 80 high, 70 medium, 50 low",
}
TAGLINE = "Every byte counts."

# Sizes, in points. macOS's standard 13-point controls are small on today's
# screens: the controls use the large control size with 15-point text, and
# the list zooms (View menu, kept in the preferences).
TEXT = 15
BANNER = 136    # the banner's height, the title bar's included
TITLEBAR = 28   # the transparent title bar over the banner
FOOTER = 60
ROW = 46        # a list row at zoom 1
ZOOMS = (0.85, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0)
# The process is python, so standardUserDefaults would be Python's: keep the
# window's preferences in ~/Library/Preferences/imgopt.plist instead
PREFS = "imgopt"
ZOOM_KEY = "ListZoom"

KIND_STYLES = {   # the status badge's colour and SF Symbol
    Kind.WAITING: (NSColor.secondaryLabelColor, "clock"),
    Kind.RUNNING: (NSColor.systemBlueColor, "gearshape.2.fill"),
    Kind.OPTIMIZED: (NSColor.systemGreenColor, "checkmark.circle.fill"),
    Kind.CONVERTED: (NSColor.systemPurpleColor, "arrow.triangle.2.circlepath"),
    Kind.NO_GAIN: (NSColor.systemGrayColor, "equal.circle.fill"),
    Kind.FAILED: (NSColor.systemRedColor, "exclamationmark.triangle.fill"),
    Kind.STOPPED: (NSColor.systemOrangeColor, "stop.circle.fill"),
}


INFO_SYMBOLS = {   # SF Symbols for the status's second line
    Info.STEP: "hammer",
    Info.FORMAT: "arrow.right.circle",
    Info.TRASHED: "trash",
    Info.KEPT: "doc.on.doc",
    Info.NOTE: "slider.horizontal.3",
    Info.COPIES: "plus.square.on.square",
    Info.DRY_RUN: "eye",
}


class Column(NamedTuple):
    ident: str
    title: str
    width: int      # at zoom 1
    right: bool     # right-aligned, in a monospaced-digit font
    key: Callable[[Row], Any]   # for sorting


COLUMNS = [
    Column("file", "File", 370, False, lambda r: os.path.basename(r.path).lower()),
    Column("before", "Before", 100, True, lambda r: r.before),
    Column("after", "After", 100, True, lambda r: -1 if r.after is None else r.after),
    Column("saved", "Saved", 190, False, lambda r: -1000.0 if r.saved is None else r.saved),
    Column("status", "Status", 360, False, lambda r: r.status),
]
BY_IDENT = {c.ident: c for c in COLUMNS}


def main(argv: list[str] | None = None) -> int:
    # macOS used to pass -psn_... to apps started from Finder
    paths = [a for a in (sys.argv[1:] if argv is None else argv) if not a.startswith("-psn_")]
    _name_app()
    # AppKit would open the process's arguments as files, including the
    # "imgopt.gui" of "python -m imgopt.gui"; PATHS are added below
    NSUserDefaults.standardUserDefaults().registerDefaults_({"NSTreatUnknownArgumentsAsOpen": "NO"})
    app = NSApplication.sharedApplication()
    # a plain python process has no bundle that says it is an app with a
    # Dock icon and menu bar
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    app.setApplicationIconImage_(icon.image())   # not Python's
    controller = Controller.alloc().init()
    app.setDelegate_(controller)
    app.setMainMenu_(_menu())
    controller.build()
    if paths:
        controller.add([os.path.abspath(p) for p in paths])
    app.activateIgnoringOtherApps_(True)
    # Ctrl-C (started from a shell) and SIGTERM quit as ⌘Q does, stopping
    # the files first. Python's own handler would raise KeyboardInterrupt
    # inside an AppKit callback, which crashes the process; MachSignals runs
    # the handler on the run loop instead.
    for sig in (signal.SIGINT, signal.SIGTERM):
        MachSignals.signal(sig, lambda signum: NSApp().terminate_(None))
    AppHelper.runEventLoop()   # logs Python exceptions in callbacks instead of crashing
    return 0


def _name_app() -> None:
    """Show imgopt, not Python, as the menu bar's app name: the process is
    python, so its bundle is Python's (unless started from the app made by
    --make-app, which has its own: see launcher.framework_python)."""
    info = NSBundle.mainBundle().infoDictionary()
    try:
        info["CFBundleName"] = NAME
    except (TypeError, ValueError, objc.error):   # immutable: keep Python's name
        pass


def _menu() -> NSMenu:
    bar = NSMenu.alloc().init()

    def submenu(title: str) -> NSMenu:
        item = NSMenuItem.alloc().init()
        bar.addItem_(item)
        menu = NSMenu.alloc().initWithTitle_(title)
        item.setSubmenu_(menu)
        return menu

    app = submenu(NAME)
    app.addItemWithTitle_action_keyEquivalent_(f"About {NAME}", "about:", "")
    app.addItem_(NSMenuItem.separatorItem())
    app.addItemWithTitle_action_keyEquivalent_(f"Hide {NAME}", "hide:", "h")
    others = app.addItemWithTitle_action_keyEquivalent_("Hide Others", "hideOtherApplications:", "h")
    others.setKeyEquivalentModifierMask_(NSEventModifierFlagOption | NSEventModifierFlagCommand)
    app.addItemWithTitle_action_keyEquivalent_("Show All", "unhideAllApplications:", "")
    app.addItem_(NSMenuItem.separatorItem())
    app.addItemWithTitle_action_keyEquivalent_(f"Quit {NAME}", "terminate:", "q")

    file = submenu("File")
    file.addItemWithTitle_action_keyEquivalent_("Open…", "openDocument:", "o")
    file.addItemWithTitle_action_keyEquivalent_("Show in Finder", "showInFinder:", "")
    file.addItem_(NSMenuItem.separatorItem())
    file.addItemWithTitle_action_keyEquivalent_("Close Window", "performClose:", "w")

    edit = submenu("Edit")
    edit.addItemWithTitle_action_keyEquivalent_("Select All", "selectAll:", "a")
    edit.addItemWithTitle_action_keyEquivalent_("Clear Finished", "clear:", "k")

    view = submenu("View")   # zooms the list
    view.addItemWithTitle_action_keyEquivalent_("Actual Size", "makeTextStandardSize:", "0")
    view.addItemWithTitle_action_keyEquivalent_("Make Text Bigger", "makeTextBigger:", "+")
    # ⌘= too: ⌘+ needs shift on most keyboards
    bigger = view.addItemWithTitle_action_keyEquivalent_("Make Text Bigger", "makeTextBigger:", "=")
    bigger.setHidden_(True)
    bigger.setAllowsKeyEquivalentWhenHidden_(True)
    view.addItemWithTitle_action_keyEquivalent_("Make Text Smaller", "makeTextSmaller:", "-")

    window = submenu("Window")
    window.addItemWithTitle_action_keyEquivalent_("Minimize", "performMiniaturize:", "m")
    window.addItemWithTitle_action_keyEquivalent_("Zoom", "performZoom:", "")
    NSApp().setWindowsMenu_(window)
    return bar


def _dropped_paths(info: Any) -> list[str]:
    urls = info.draggingPasteboard().readObjectsForClasses_options_(
        [NSURL], {NSPasteboardURLReadingFileURLsOnlyKey: True})
    return [u.path() for u in urls or []]


class DropView(NSView):
    """The window's content view: accepts files dropped outside the list
    (which takes its own drops, to highlight itself), and lights up the drop
    zone meanwhile."""

    controller = None

    def mouseDownCanMoveWindow(self):   # see views.Label
        return False

    def draggingEntered_(self, info):
        ok = bool(_dropped_paths(info))
        self._highlight(ok)
        return NSDragOperationCopy if ok else NSDragOperationNone

    def draggingExited_(self, info):
        self._highlight(False)

    def performDragOperation_(self, info):
        self._highlight(False)
        paths = _dropped_paths(info)
        if paths and self.controller is not None:
            self.controller.add(paths)
        return bool(paths)

    @objc.python_method
    def _highlight(self, on: bool) -> None:
        if self.controller is not None:
            self.controller.drop_zone.set_highlighted(on)


# building blocks of the window

def _auto(view: Any) -> Any:
    """VIEW, laid out by constraints."""
    view.setTranslatesAutoresizingMaskIntoConstraints_(False)
    return view


def _activate(*constraints: Any) -> None:
    NSLayoutConstraint.activateConstraints_(list(constraints))


def _pin(view: Any, to: Any, leading: float = 0, trailing: float = 0) -> list[Any]:
    """Constraints putting VIEW between TO's sides, inset by LEADING and TRAILING."""
    return [view.leadingAnchor().constraintEqualToAnchor_constant_(to.leadingAnchor(), leading),
            view.trailingAnchor().constraintEqualToAnchor_constant_(to.trailingAnchor(), -trailing)]


def _size(view: Any, width: float | None = None, height: float | None = None) -> Any:
    if width is not None:
        view.widthAnchor().constraintEqualToConstant_(width).setActive_(True)
    if height is not None:
        view.heightAnchor().constraintEqualToConstant_(height).setActive_(True)
    return view


def _label(text: str, font: NSFont, color: NSColor | None = None) -> NSTextField:
    label = Label.labelWithString_(text)
    label.setFont_(font)
    if color is not None:
        label.setTextColor_(color)
    return label


def _stack(views: list, vertical: bool = False, spacing: float = 10) -> NSStackView:
    stack = _auto(Stack.stackViewWithViews_(views))
    stack.setOrientation_(1 if vertical else 0)   # NSUserInterfaceLayoutOrientation
    stack.setSpacing_(spacing)
    stack.setAlignment_(NSLayoutAttributeLeading if vertical else NSLayoutAttributeCenterY)
    return stack


def _large(control: Any) -> Any:
    control.setControlSize_(NSControlSizeLarge)
    control.setFont_(NSFont.systemFontOfSize_(TEXT))
    return control


def _checkbox(title: str, tip: str) -> NSButton:
    box = _large(NSButton.checkboxWithTitle_target_action_(title, None, None))
    box.setToolTip_(tip)
    return box


def _button(title: str, image: str, target: Any, action: str) -> NSButton:
    img = symbol(image, TEXT)
    if img is None:
        button = NSButton.buttonWithTitle_target_action_(title, target, action)
    else:
        button = NSButton.buttonWithTitle_image_target_action_(title, img, target, action)
        button.setImagePosition_(NSImageLeading)
    return _large(button)


def _card(title: str, rows: list, stretch: bool) -> tuple[Card, NSStackView]:
    """A card headed TITLE with ROWS stacked; STRETCH: it takes the strip's
    spare width."""
    card = _auto(Card.alloc().initWithFrame_(NSMakeRect(0, 0, 200, 100)))
    heading = Label.labelWithString_("")
    heading.setAttributedStringValue_(NSAttributedString.alloc().initWithString_attributes_(title.upper(), {
        NSFontAttributeName: NSFont.systemFontOfSize_weight_(12, NSFontWeightBold),
        NSForegroundColorAttributeName: NSColor.secondaryLabelColor(),
        NSKernAttributeName: 1.2,
    }))
    stack = _stack([heading, *rows], vertical=True, spacing=12)
    stack.setCustomSpacing_afterView_(14, heading)
    stack.setHuggingPriority_forOrientation_(249 if stretch else 750, 0)
    card.addSubview_(stack)
    _activate(stack.topAnchor().constraintEqualToAnchor_constant_(card.topAnchor(), 16),
              *_pin(stack, card, 20, 20),
              card.bottomAnchor().constraintGreaterThanOrEqualToAnchor_constant_(stack.bottomAnchor(), 18))
    return card, stack


class Cell(NSTableCellView):
    """A list cell. It places its subviews itself, for the list's zoom
    (SCALE), and passes a selected row's background style on to its drawn
    views and its second label."""

    def initWithFrame_(self, frame):
        self = objc.super(Cell, self).initWithFrame_(frame)   # noqa: PLW0642 (the Cocoa init pattern)
        if self is None:
            return None
        self.scale = 1.0
        self.drawn = None     # SavedBar or StatusBadge
        self.second = None    # the file's folder
        self.spinner = None
        self.thumb = None     # the file's thumbnail
        return self

    def setBackgroundStyle_(self, style):
        objc.super(Cell, self).setBackgroundStyle_(style)
        if self.drawn is not None:
            self.drawn.set_emphasized(style)
        if self.second is not None:
            self.second.cell().setBackgroundStyle_(style)

    def resizeSubviewsWithOldSize_(self, old):
        self.place()

    @objc.python_method
    def place(self) -> None:
        b = self.bounds()
        w, h, s = b.size.width, b.size.height, self.scale
        label = self.textField()
        if self.thumb is not None:   # the file: thumbnail, name, folder
            th = h - 8 * s
            tw = th * 4 / 3   # wider than square: logos and banners are
            self.thumb.setFrame_(NSMakeRect(2, (h - th) / 2, tw, th))
            x = 2 + tw + 10 * s
            nh = label.intrinsicContentSize().height
            fh = self.second.intrinsicContentSize().height
            y = (h - nh - fh) / 2
            self.second.setFrame_(NSMakeRect(x, y, w - x - 4, fh))
            label.setFrame_(NSMakeRect(x, y + fh, w - x - 4, nh))
        elif self.drawn is not None:
            self.drawn.setFrame_(NSMakeRect(2, 0, w - 6, h))
            if self.spinner is not None:
                side = 16 * s
                self.spinner.setFrame_(NSMakeRect(2 + self.drawn.pill_width() + 8 * s, self.drawn.first_mid() - side / 2,
                                                  side, side))
        elif label is not None:
            th = label.intrinsicContentSize().height
            label.setFrame_(NSMakeRect(2, (h - th) / 2, w - 8, th))


class Controller(NSObject):
    """App delegate, window delegate, and the table's data source and
    delegate."""

    def init(self):
        self = objc.super(Controller, self).init()   # noqa: PLW0642 (the Cocoa init pattern)
        if self is None:
            return None
        self.runner = Runner()
        self.thumbs = Thumbnails()
        self.images: dict[str, NSImage] = {}   # thumbnails made, by path
        self.order: list[int] = []        # table row -> runner row
        self.sort: tuple[Callable[[Row], Any], bool] | None = None
        self.shown: set[str] = set()      # messages already shown
        self.pending: list[tuple[str, str]] = []   # alerts to show
        self.quitting = False
        self.was_running = False
        self.ticks = 0
        self.window = None
        self.prefs = NSUserDefaults.alloc().initWithSuiteName_(PREFS)
        saved = self.prefs.doubleForKey_(ZOOM_KEY) or 1.0   # 0: not set
        self.zoom = min(ZOOMS, key=lambda z: abs(z - saved))
        return self

    # building the window

    @objc.python_method
    def build(self) -> None:
        w, h = 1180, 800
        style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
                 | NSWindowStyleMaskResizable | NSWindowStyleMaskFullSizeContentView)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, w, h), style, NSBackingStoreBuffered, False)
        self.window.setTitle_(NAME)   # hidden, but in the Window menu and Mission Control
        self.window.setTitleVisibility_(NSWindowTitleHidden)
        self.window.setTitlebarAppearsTransparent_(True)   # the banner shows through
        self.window.setContentMinSize_((1040, 660))
        self.window.setDelegate_(self)
        content = DropView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        content.controller = self
        content.registerForDraggedTypes_([NSPasteboardTypeFileURL])
        self.window.setContentView_(content)

        banner = self._banner(content)
        strip = self._control_cards()
        content.addSubview_(strip)
        footer, separator = self._footer()
        content.addSubview_(separator)
        content.addSubview_(footer)

        self.scroll = _auto(NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, w, 400)))
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setBorderType_(0)
        self.table = self._table()
        self.scroll.setDocumentView_(self.table)
        content.addSubview_(self.scroll)

        self.drop_zone = _auto(DropZone.alloc().initWithFrame_(NSMakeRect(0, 0, 400, 300)))
        kinds = sorted({e.removeprefix(".").upper() for e in IMAGE_EXTS} - {"JPEG"})
        self.drop_zone.subtitle = " · ".join(kinds) + "  —  or click to choose"
        self.drop_zone.on_click = lambda: self.openDocument_(None)
        content.addSubview_(self.drop_zone)   # drops on it reach the content view

        _activate(
            strip.topAnchor().constraintEqualToAnchor_constant_(banner.bottomAnchor(), 18),
            *_pin(strip, content, 20, 20),
            self.scroll.topAnchor().constraintEqualToAnchor_constant_(strip.bottomAnchor(), 18),
            *_pin(self.scroll, content),
            self.scroll.bottomAnchor().constraintEqualToAnchor_(separator.topAnchor()),
            self.drop_zone.topAnchor().constraintEqualToAnchor_(self.scroll.topAnchor()),
            self.drop_zone.bottomAnchor().constraintEqualToAnchor_constant_(separator.topAnchor(), -20),
            *_pin(self.drop_zone, content, 20, 20),
            *_pin(separator, content),
            separator.bottomAnchor().constraintEqualToAnchor_(footer.topAnchor()),
            *_pin(footer, content, 20, 20),
            footer.bottomAnchor().constraintEqualToAnchor_(content.bottomAnchor()),
            footer.heightAnchor().constraintEqualToConstant_(FOOTER),
        )

        self._load_presets()
        self._set_zoom(self.zoom)
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.1, self, "tick:", None, True)
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)   # also while scrolling
        self.update()

    @objc.python_method
    def _banner(self, content: NSView) -> Banner:
        """The top: icon and name on the left, the totals and the savings
        ring on the right."""
        banner = _auto(Banner.alloc().initWithFrame_(NSMakeRect(0, 0, 1000, BANNER)))
        content.addSubview_(banner)
        mid = TITLEBAR + (BANNER - TITLEBAR) / 2   # from the top: the middle below the title bar

        logo = _size(_auto(NSImageView.imageViewWithImage_(icon.image())), 84, 84)
        title = _label(NAME, rounded(36, NSFontWeightBold), white())
        tagline = _label(TAGLINE, NSFont.systemFontOfSize_weight_(16, NSFontWeightMedium), white(0.8))
        version = _label(f"Version {__version__}", NSFont.systemFontOfSize_(12), white(0.6))
        name = _stack([title, tagline, version], vertical=True, spacing=0)
        name.setCustomSpacing_afterView_(4, tagline)

        self.ring = _size(_auto(SavingsRing.alloc().initWithFrame_(NSMakeRect(0, 0, 92, 92))), 92, 92)
        self.big = _label("", rounded(32, NSFontWeightBold, digits=True), white())
        self.line2 = _label("", NSFont.systemFontOfSize_weight_(15, NSFontWeightSemibold), white(0.9))
        self.line3 = _label("", NSFont.monospacedDigitSystemFontOfSize_weight_(13, NSFontWeightRegular), white(0.75))
        numbers = _stack([self.big, self.line2, self.line3], vertical=True, spacing=1)
        numbers.setAlignment_(NSLayoutAttributeTrailing)
        for v in (logo, name, numbers, self.ring):
            banner.addSubview_(v)
        _activate(
            banner.topAnchor().constraintEqualToAnchor_(content.topAnchor()),
            *_pin(banner, content),
            banner.heightAnchor().constraintEqualToConstant_(BANNER),
            logo.leadingAnchor().constraintEqualToAnchor_constant_(banner.leadingAnchor(), 22),
            name.leadingAnchor().constraintEqualToAnchor_constant_(logo.trailingAnchor(), 12),
            self.ring.trailingAnchor().constraintEqualToAnchor_constant_(banner.trailingAnchor(), -30),
            numbers.trailingAnchor().constraintEqualToAnchor_constant_(self.ring.leadingAnchor(), -20),
            *[v.centerYAnchor().constraintEqualToAnchor_constant_(banner.topAnchor(), mid)
              for v in (logo, name, numbers, self.ring)],
        )
        return banner

    @objc.python_method
    def _control_cards(self) -> NSStackView:
        """The controls, on three cards side by side."""
        self.preset = _large(NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 200, 30), False))
        self.preset.setTarget_(self)
        self.preset.setAction_("presetChanged:")
        self.preset.setContentHuggingPriority_forOrientation_(200, 0)   # takes the row's width
        self.quality_mode = _large(NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 170, 30), False))
        self.quality_mode.addItemsWithTitles_([LOSSLESS, ENCODER, VISUAL])
        self.quality_mode.setTarget_(self)
        self.quality_mode.setAction_("qualityModeChanged:")
        self.quality_mode.setContentHuggingPriority_forOrientation_(200, 0)
        self.mode = LOSSLESS
        self.qualities = {ENCODER: 80, VISUAL: 80}   # each lossy mode keeps its own value
        self.quality = NSSlider.sliderWithValue_minValue_maxValue_target_action_(80, 0, 100, self, "qualityChanged:")
        self.quality.setControlSize_(NSControlSizeLarge)
        self.quality.widthAnchor().constraintGreaterThanOrEqualToConstant_(200).setActive_(True)
        self.quality.setContentHuggingPriority_forOrientation_(200, 0)
        self.quality_label = _size(_label("80", rounded(24, NSFontWeightBold, digits=True)), 48)
        self.quality_label.setAlignment_(NSTextAlignmentRight)
        self.max = _checkbox("Max effort", "Slowest, strongest settings")
        self.keep_meta = _checkbox("Keep metadata", "Keep EXIF, XMP and comments (colour profiles and JPEG rotation are always kept)")
        self.formats = _large(NSSegmentedControl.segmentedControlWithLabels_trackingMode_target_action_(
            [f.upper() for f in FORMATS], NSSegmentSwitchTrackingSelectAny, self, "formatsChanged:"))
        self.formats.setToolTip_("Also try these formats; the smallest file is written next to the original")
        self.replace = _checkbox("Replace originals", "When another format wins, move the original to the Trash")
        self.dry_run = _checkbox("Dry run", "Only show what would be saved; change nothing")
        caption = _label("The smallest file wins.", NSFont.systemFontOfSize_(13), NSColor.secondaryLabelColor())

        slider_row = _stack([self.quality, self.quality_label], spacing=12)
        compression, inner = _card("Compression", [
            _stack([_label("Preset", NSFont.systemFontOfSize_(TEXT)), self.preset]),
            _stack([_label("Quality", NSFont.systemFontOfSize_(TEXT)), self.quality_mode]),
            slider_row,
        ], stretch=True)
        formats, formats_inner = _card("Also try", [self.formats, self.replace, caption], stretch=True)
        self.formats.setSegmentDistribution_(NSSegmentDistributionFillEqually)
        options, _ = _card("Options", [self.max, self.keep_meta, self.dry_run], stretch=False)
        # as wide as their cards: the preset, the slider and the formats grow
        for row, stack in [*((r, inner) for r in inner.arrangedSubviews()[1:]), (self.formats, formats_inner)]:
            row.widthAnchor().constraintEqualToAnchor_(stack.widthAnchor()).setActive_(True)

        strip = _stack([compression, formats, options], spacing=16)
        strip.setAlignment_(NSLayoutAttributeTop)
        # the window's width: Options as narrow as it can be, the other two share the rest
        strip.setDistribution_(NSStackViewDistributionFill)
        formats.widthAnchor().constraintEqualToAnchor_(compression.widthAnchor()).setActive_(True)
        for card in (formats, options):   # one height: the tallest
            card.heightAnchor().constraintEqualToAnchor_(compression.heightAnchor()).setActive_(True)
        shortest = compression.heightAnchor().constraintEqualToConstant_(0)
        shortest.setPriority_(1)
        shortest.setActive_(True)
        return strip

    @objc.python_method
    def _footer(self) -> tuple[NSStackView, NSBox]:
        add = _button("Add…", "plus", self, "openDocument:")
        add.setToolTip_("Choose images or folders to optimize")
        self.footer = _label("", NSFont.systemFontOfSize_(14), NSColor.secondaryLabelColor())
        self.footer.setLineBreakMode_(NSLineBreakByTruncatingMiddle)
        self.footer.setContentHuggingPriority_forOrientation_(1, 0)       # takes the spare width
        self.footer.setContentCompressionResistancePriority_forOrientation_(250, 0)
        self.progress = _size(NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(0, 0, 180, 20)), 180)
        self.progress.setStyle_(NSProgressIndicatorStyleBar)
        self.progress.setIndeterminate_(False)
        self.progress.setMinValue_(0)
        self.progress.setMaxValue_(1)
        self.clear_button = _button("Clear", "checkmark.circle", self, "clear:")
        self.clear_button.setToolTip_("Remove finished files from the list")
        # Stop while running; after: Continue, the stopped files again, or
        # else Redo, the files done again; both with the settings as they
        # are then (changed if it took too long, or to try others)
        self.stop_button = _button("Stop", "stop.fill", self, "stopOrRerun:")
        footer = _stack([add, self.footer, self.progress, self.clear_button, self.stop_button], spacing=14)
        separator = _auto(Separator.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 1)))
        separator.setBoxType_(NSBoxSeparator)
        _size(separator, height=1)
        return footer, separator

    @objc.python_method
    def _table(self) -> NSTableView:
        table = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 1180, 400))
        for c in COLUMNS:
            column = NSTableColumn.alloc().initWithIdentifier_(c.ident)
            column.setTitle_(c.title)
            column.setWidth_(c.width)
            column.setMinWidth_(c.width * 0.5)
            column.setSortDescriptorPrototype_(NSSortDescriptor.sortDescriptorWithKey_ascending_(c.ident, True))
            column.headerCell().setFont_(NSFont.systemFontOfSize_weight_(13, NSFontWeightMedium))
            if c.right:
                column.headerCell().setAlignment_(NSTextAlignmentRight)
            table.addTableColumn_(column)
        header = table.headerView()
        header.setFrame_(NSMakeRect(0, 0, header.frame().size.width, 30))   # room for the larger font
        table.setStyle_(NSTableViewStyleInset)
        table.setGridStyleMask_(NSTableViewGridNone)
        table.setColumnAutoresizingStyle_(NSTableViewFirstColumnOnlyAutoresizingStyle)
        table.setAllowsMultipleSelection_(True)
        table.setDataSource_(self)
        table.setDelegate_(self)
        table.setTarget_(self)
        table.setDoubleAction_("showInFinder:")
        table.registerForDraggedTypes_([NSPasteboardTypeFileURL])
        menu = NSMenu.alloc().init()
        menu.addItemWithTitle_action_keyEquivalent_("Show in Finder", "showInFinder:", "")
        table.setMenu_(menu)
        return table

    # presets and controls

    @objc.python_method
    def _load_presets(self) -> None:
        self.preset.removeAllItems()
        self.preset.addItemWithTitle_(NO_PRESET)
        try:
            self.preset.addItemsWithTitles_(presets())
        except ValueError as e:
            self._alert("The config file can't be read", str(e))
        self._apply(None)

    def presetChanged_(self, sender):
        self._apply(self._preset())

    @objc.python_method
    def _preset(self) -> str | None:
        title = self.preset.titleOfSelectedItem()
        return None if title == NO_PRESET else title

    @objc.python_method
    def _apply(self, preset: str | None) -> None:
        """Set the controls to PRESET's values (with the config file's)."""
        try:
            values = preset_values(preset)
        except ValueError as e:
            self._alert(f"Preset {preset} can't be used" if preset else "The config file can't be used", str(e))
            return
        visual = values.get("perception_quality")   # left out when off
        self.qualities = {ENCODER: values["quality"], VISUAL: visual or 80}
        # -Q implies lossy
        self._set_mode(VISUAL if visual is not None else ENCODER if values["lossy"] else LOSSLESS)
        self.max.setState_(values["max"])
        self.keep_meta.setState_(values["keep_meta"])
        for i, fmt in enumerate(FORMATS):
            self.formats.setSelected_forSegment_(fmt in values["best"], i)
        self.replace.setState_(values["replace"])
        self.formatsChanged_(None)

    @objc.python_method
    def _controls(self) -> dict[str, Any]:
        return {
            "lossy": self.mode != LOSSLESS,
            "quality": self.qualities[ENCODER],
            "perception_quality": self.qualities[VISUAL] if self.mode == VISUAL else None,
            "max": bool(self.max.state()),
            "keep_meta": bool(self.keep_meta.state()),
            "best": [fmt for i, fmt in enumerate(FORMATS) if self.formats.isSelectedForSegment_(i)],
            "replace": bool(self.replace.state()),
        }

    def qualityChanged_(self, sender):
        if self.mode != LOSSLESS:
            self.qualities[self.mode] = int(self.quality.intValue())
        self.quality_label.setStringValue_(str(self.quality.intValue()))

    def qualityModeChanged_(self, sender):
        self._set_mode(self.quality_mode.titleOfSelectedItem())

    @objc.python_method
    def _set_mode(self, mode: str) -> None:
        """Make the slider set MODE's quality; lossless: the slider is off and
        dimmed, showing the encoder quality."""
        self.mode = mode
        self.quality_mode.selectItemWithTitle_(mode)
        shown = ENCODER if mode == LOSSLESS else mode
        lo, hi = RANGES[shown]
        self.quality.setMinValue_(lo)
        self.quality.setMaxValue_(hi)
        self.quality.setIntValue_(self.qualities[shown])
        self.quality_label.setStringValue_(str(self.qualities[shown]))
        lossy = mode != LOSSLESS
        self.quality.setEnabled_(lossy)
        self.quality_label.setTextColor_(NSColor.labelColor() if lossy else NSColor.tertiaryLabelColor())
        self.quality.setToolTip_(MODE_TIPS[mode])
        self.quality_mode.setToolTip_(MODE_TIPS[mode])

    def formatsChanged_(self, sender):
        self.replace.setEnabled_(any(self.formats.isSelectedForSegment_(i) for i in range(len(FORMATS))))

    # adding files

    @objc.python_method
    def add(self, paths: list[str]) -> None:
        if (options := self._options()) is not None:
            self.runner.submit(paths, options)
            self.update()

    @objc.python_method
    def _options(self) -> dict[str, Any] | None:
        """The run's options from the controls; None (with an alert) if the
        config file can't be used."""
        try:
            return run_options(self._preset(), self._controls(), bool(self.dry_run.state()))
        except ValueError as e:
            self._alert("The config file can't be used", str(e))
            return None

    def openDocument_(self, sender):
        panel = NSOpenPanel.openPanel()
        panel.setCanChooseFiles_(True)
        panel.setCanChooseDirectories_(True)
        panel.setAllowsMultipleSelection_(True)
        panel.setPrompt_("Optimize")

        def done(response):
            if response == NSModalResponseOK:
                self.add([u.path() for u in panel.URLs()])

        panel.beginSheetModalForWindow_completionHandler_(self.window, done)

    def application_openFiles_(self, app, filenames):
        """Files dropped on the Dock icon, or opened with the app."""
        self.add(list(filenames))
        app.replyToOpenOrPrint_(0)   # NSApplicationDelegateReplySuccess

    # actions

    def stopOrRerun_(self, sender):
        if self.runner.running:
            self.runner.stop()
            return
        if (options := self._options()) is not None:
            if self.runner.can_resume():
                self.runner.resume(options)
            else:
                self.runner.redo(options)
            self.update()

    def clear_(self, sender):
        self.runner.clear()
        self._reload()

    def about_(self, sender):
        NSApp().orderFrontStandardAboutPanelWithOptions_({"ApplicationName": NAME, "ApplicationVersion": __version__})

    def showInFinder_(self, sender):
        selected = self.table.selectedRowIndexes()
        clicked = self.table.clickedRow()
        if clicked >= 0 and not selected.containsIndex_(clicked):   # right-click outside the selection
            indexes = [clicked]
        else:
            indexes = [i for i in range(len(self.order)) if selected.containsIndex_(i)]
        paths = [self.runner.rows[self.order[i]].current for i in indexes]
        urls = [NSURL.fileURLWithPath_(p) for p in paths if os.path.exists(p)]
        if urls:
            NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_(urls)

    # zoom

    def makeTextBigger_(self, sender):
        self._set_zoom(next((z for z in ZOOMS if z > self.zoom), self.zoom))

    def makeTextSmaller_(self, sender):
        self._set_zoom(next((z for z in reversed(ZOOMS) if z < self.zoom), self.zoom))

    def makeTextStandardSize_(self, sender):
        self._set_zoom(1.0)

    @objc.python_method
    def _set_zoom(self, zoom: float) -> None:
        self.zoom = zoom
        self.prefs.setDouble_forKey_(zoom, ZOOM_KEY)
        self.table.setRowHeight_(round(ROW * zoom))
        for column in self.table.tableColumns():
            c = BY_IDENT[column.identifier()]
            column.setMinWidth_(c.width * zoom * 0.5)
            column.setWidth_(c.width * zoom)
        self.table.reloadData()

    # updating

    def tick_(self, timer):
        changed, messages = self.runner.poll()
        new = [m for m in dict.fromkeys(messages) if m not in self.shown]   # e.g. missing tools: once
        self.shown.update(new)
        if new:
            self._alert("imgopt", "\n".join(new))
        self._show_alerts()
        if len(self.order) != len(self.runner.rows) or (changed and self.sort):
            self._reload()
        elif changed:
            position = {r: i for i, r in enumerate(self.order)}
            self._reload_rows([position[r] for r in changed])
        self._thumbnails_made()
        self.ticks += 1
        if self.ticks % 10 == 0:   # each second: the working files' times
            rows = self.runner.rows
            running = [i for i, r in enumerate(self.order) if rows[r].state is State.RUNNING]
            self._reload_rows(running, range(len(COLUMNS) - 1, len(COLUMNS)))
        if changed or messages or self.quitting:
            self.update()

    @objc.python_method
    def _reload_rows(self, rows: list[int], columns: range = range(len(COLUMNS))) -> None:
        if not rows:
            return
        indexes = NSMutableIndexSet.indexSet()
        for i in rows:
            indexes.addIndex_(i)
        cols = NSMutableIndexSet.indexSet()
        for c in columns:
            cols.addIndex_(c)
        self.table.reloadDataForRowIndexes_columnIndexes_(indexes, cols)

    @objc.python_method
    def _thumbnails_made(self) -> None:
        made = set(self.thumbs.poll())
        if made:
            rows = self.runner.rows
            self._reload_rows([i for i, r in enumerate(self.order) if rows[r].current in made], range(1))

    @objc.python_method
    def _thumbnail(self, path: str) -> NSImage:
        """PATH's thumbnail, or its Finder icon until it is made, or if it
        can't be."""
        if (image := self.images.get(path)) is not None:
            return image
        made, data = self.thumbs.get(path)
        image = NSImage.alloc().initWithData_(data) if data else None
        if image is None:
            image = NSWorkspace.sharedWorkspace().iconForFile_(path)
        if made:
            self.images[path] = image
        return image

    @objc.python_method
    def _reload(self) -> None:
        n = len(self.runner.rows)
        self.order = list(range(n))
        if self.sort:
            key, ascending = self.sort
            rows = self.runner.rows
            self.order.sort(key=lambda i: key(rows[i]), reverse=not ascending)
        self.table.reloadData()
        self.update()

    @objc.python_method
    def update(self) -> None:
        running = self.runner.running
        if self.quitting and not running:
            self.quitting = False
            NSApp().replyToApplicationShouldTerminate_(True)
            return
        empty = not self.runner.rows
        self.drop_zone.setHidden_(not empty)
        self.scroll.setHidden_(empty)
        self._stop_or_rerun(running)
        t = self.runner.totals()
        self._show_totals(t)
        text = _progress_text(t, self.runner.counts())
        if self.quitting:
            text = "Stopping… " + text
        self.footer.setStringValue_(text)
        self.footer.setToolTip_(self.runner.summary() or None)
        self.progress.setHidden_(not running)
        self.progress.setDoubleValue_(t.finished / t.total if t.total else 0)
        left = t.total - t.finished
        NSApp().dockTile().setBadgeLabel_(str(left) if running and left else None)
        if self.was_running and not running and not NSApp().isActive():
            NSApp().requestUserAttention_(NSInformationalRequest)   # a batch is done: bounce once
        self.was_running = running

    @objc.python_method
    def _stop_or_rerun(self, running: bool) -> None:
        resume = not running and self.runner.can_resume()
        redo = not running and not resume and self.runner.can_redo()
        if resume:
            title, image, tip = "Continue", "play.fill", "Go on with the stopped files, with the settings as they are now"
        elif redo:
            title, image, tip = ("Redo", "arrow.clockwise",
                                 "Optimize the files again, as they are now, with the settings as they are now")
        else:
            title, image, tip = "Stop", "stop.fill", "Stop; Continue goes on later"
        if self.stop_button.title() != title:
            self.stop_button.setTitle_(title)
            self.stop_button.setImage_(symbol(image, TEXT))
            self.stop_button.setToolTip_(tip)
        self.stop_button.setEnabled_(running or resume or redo)

    @objc.python_method
    def _show_totals(self, t: Totals) -> None:
        if t.files:
            self.big.setStringValue_(size_text(t.saved))
            verb = "would be saved" if t.dry_run else "saved"
            self.line2.setStringValue_(f"{verb} · {t.share:.1f}% smaller")
            self.line3.setStringValue_(f"{t.files} file{'s' if t.files != 1 else ''} · "
                                       f"{size_text(t.before)} → {size_text(t.after)}")
            self.ring.set_share(t.share)
        else:
            self.big.setStringValue_("Ready")
            self.line2.setStringValue_("Drop images to start")
            self.line3.setStringValue_("")
            self.ring.set_share(None)

    @objc.python_method
    def _alert(self, title: str, text: str) -> None:
        """Show an alert sheet, after those showing."""
        self.pending.append((title, text))

    @objc.python_method
    def _show_alerts(self) -> None:
        # Sheets, not runModal: a modal loop inside the timer would run the
        # timer again, nested. Alerts wait while one is up, then go together.
        if not self.pending or self.window is None or not self.window.isVisible() or self.window.attachedSheet():
            return
        titles = {t for t, _ in self.pending}
        alert = NSAlert.alloc().init()
        alert.setIcon_(NSApp().applicationIconImage())   # alerts default to the bundle's icon: Python's
        alert.setMessageText_(titles.pop() if len(titles) == 1 else NAME)
        alert.setInformativeText_("\n\n".join(text for _, text in self.pending))
        self.pending = []
        alert.beginSheetModalForWindow_completionHandler_(self.window, None)

    # table data source and delegate

    def numberOfRowsInTableView_(self, table):
        return len(self.order)

    def tableView_viewForTableColumn_row_(self, table, column, i):
        ident = column.identifier()
        cell = table.makeViewWithIdentifier_owner_(ident, self)
        if cell is None:
            cell = _new_cell(ident)
        row = self.runner.rows[self.order[i]]
        self._fill(cell, ident, row)
        cell.place()
        return cell

    @objc.python_method
    def _fill(self, cell: Cell, ident: str, row: Row) -> None:
        s = cell.scale = self.zoom
        failed = row.result is not None and not row.result.ok
        color = _text_color(row)
        label = cell.textField()
        match ident:
            case "file":
                path = row.current
                cell.thumb.image = self._thumbnail(path)
                cell.thumb.scale = s
                cell.thumb.setNeedsDisplay_(True)
                label.setFont_(NSFont.systemFontOfSize_weight_(15 * s, NSFontWeightMedium))
                label.setStringValue_(os.path.basename(path))
                label.setTextColor_(color)
                label.setToolTip_(path)
                cell.second.setFont_(NSFont.systemFontOfSize_(12 * s))
                cell.second.setStringValue_(_folder(path))
            case "before" | "after":
                after = ident == "after"
                size = row.after if after else row.before
                label.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(
                    15 * s, NSFontWeightSemibold if after else NSFontWeightRegular))
                label.setStringValue_("" if size is None else size_text(size))
                # before in grey: the size after is what counts
                label.setTextColor_(color if after or failed else NSColor.secondaryLabelColor())
            case "saved":
                bar = cell.drawn
                bar.scale = s
                bar.share = None if failed else row.saved
                bar.setNeedsDisplay_(True)
            case "status":
                badge = cell.drawn
                kind, detail, more = row.badge
                if kind is Kind.RUNNING and row.started is not None:   # still alive: the time counts up
                    detail = _elapsed(time.monotonic() - row.started)   # the step: on the second line
                if row.warnings:
                    detail = "⚠ " + (detail or row.short_warnings[0])
                badge.scale = s
                badge.label = kind.value
                badge.detail = detail
                badge.more = [(INFO_SYMBOLS[info], t) for info, t in more]
                color, badge.icon = KIND_STYLES[kind]
                badge.color = color()
                running = kind is Kind.RUNNING
                badge.lead = 24 * s if running else 0
                badge.setToolTip_("\n".join(row.warnings) or ", ".join(filter(None, (kind.value, detail, *(t for _, t in more)))))
                badge.setNeedsDisplay_(True)
                cell.spinner.setHidden_(not running)
                if running:
                    cell.spinner.startAnimation_(None)
                else:
                    cell.spinner.stopAnimation_(None)

    def tableView_sortDescriptorsDidChange_(self, table, old):
        descriptors = table.sortDescriptors()
        if descriptors:
            d = descriptors[0]
            self.sort = (BY_IDENT[d.key()].key, bool(d.ascending()))
        else:
            self.sort = None
        self._reload()

    def tableView_validateDrop_proposedRow_proposedDropOperation_(self, table, info, row, operation):
        if not _dropped_paths(info):
            return NSDragOperationNone
        table.setDropRow_dropOperation_(-1, NSTableViewDropOn)   # highlight the whole table
        return NSDragOperationCopy

    def tableView_acceptDrop_row_dropOperation_(self, table, info, row, operation):
        paths = _dropped_paths(info)
        if paths:
            self.add(paths)
        return bool(paths)

    # app delegate

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return True

    def applicationShouldTerminate_(self, app):
        """Stop first, so files being processed finish their writes."""
        if not self.runner.running:
            return NSTerminateNow
        self.quitting = True
        self.runner.stop()
        return NSTerminateLater


def _new_cell(ident: str) -> Cell:
    cell = Cell.alloc().initWithFrame_(NSMakeRect(0, 0, BY_IDENT[ident].width, ROW))
    cell.setIdentifier_(ident)
    if ident in ("saved", "status"):
        cls = SavedBar if ident == "saved" else StatusBadge
        cell.drawn = cls.alloc().initWithFrame_(cell.bounds())
        cell.addSubview_(cell.drawn)
        if ident == "status":
            cell.spinner = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(0, 0, 16, 16))
            cell.spinner.setStyle_(NSProgressIndicatorStyleSpinning)
            cell.spinner.setControlSize_(NSControlSizeSmall)
            cell.spinner.setDisplayedWhenStopped_(False)
            cell.addSubview_(cell.spinner)
        return cell
    label = NSTextField.labelWithString_("")
    label.setLineBreakMode_(NSLineBreakByTruncatingMiddle)
    cell.addSubview_(label)
    cell.setTextField_(label)
    if ident == "file":
        cell.thumb = Thumb.alloc().initWithFrame_(NSMakeRect(0, 0, 48, 36))
        cell.addSubview_(cell.thumb)
        cell.second = NSTextField.labelWithString_("")
        cell.second.setTextColor_(NSColor.secondaryLabelColor())
        cell.second.setLineBreakMode_(NSLineBreakByTruncatingMiddle)
        cell.addSubview_(cell.second)
    else:
        label.setAlignment_(NSTextAlignmentRight)
    return cell


def _elapsed(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m // 60}:{m % 60:02}:{s:02}" if m >= 60 else f"{m}:{s:02}"


def _folder(path: str) -> str:
    """PATH's folder, with ~ for the home folder."""
    folder = os.path.dirname(path)
    home = os.path.expanduser("~")
    return "~" + folder[len(home):] if folder == home or folder.startswith(home + os.sep) else folder


def _text_color(row: Row) -> NSColor:
    if row.result is not None and not row.result.ok:
        return NSColor.systemRedColor()
    if row.state in (State.WAITING, State.STOPPED):
        return NSColor.secondaryLabelColor()
    return NSColor.labelColor()


def _progress_text(t: Totals, counts: dict[State, int]) -> str:
    """The footer: how far the list is."""
    if not t.total:
        return "Nothing here yet: drop images or folders on the window or the Dock icon"
    parts = [f"{t.finished} of {t.total} done"]
    parts += [f"{counts[s]} {label}" for s, label in ((State.RUNNING, "working"), (State.WAITING, "waiting"))
              if counts[s]]
    return " · ".join(parts)
