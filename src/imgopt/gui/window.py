# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""The app window: drop images and folders on it, or on the Dock icon, to
optimize them; a table shows each file's sizes and result as it finishes.

    python -m imgopt.gui [FILE|DIR ...]
    imgopt --make-app ~/Applications/imgopt     # an app that runs this

The work happens in runner.Runner; this module is only the AppKit side.
"""

import os
import sys
from collections.abc import Callable
from typing import Any, NamedTuple

import objc
from AppKit import (
    NSAlert,
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyRegular,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSDragOperationCopy,
    NSDragOperationNone,
    NSEventModifierFlagCommand,
    NSEventModifierFlagOption,
    NSFont,
    NSLineBreakByTruncatingMiddle,
    NSMenu,
    NSMenuItem,
    NSModalResponseOK,
    NSOpenPanel,
    NSPasteboardTypeFileURL,
    NSPasteboardURLReadingFileURLsOnlyKey,
    NSPopUpButton,
    NSScrollView,
    NSSegmentedControl,
    NSSegmentSwitchTrackingSelectAny,
    NSSlider,
    NSStackView,
    NSStackViewGravityLeading,
    NSStackViewGravityTrailing,
    NSTableCellView,
    NSTableColumn,
    NSTableView,
    NSTableViewDropOn,
    NSTerminateLater,
    NSTerminateNow,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
    NSViewHeightSizable,
    NSViewMaxXMargin,
    NSViewMaxYMargin,
    NSViewMinXMargin,
    NSViewMinYMargin,
    NSViewWidthSizable,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable,
    NSWindowStyleMaskTitled,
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
from PyObjCTools import AppHelper

from imgopt import __version__
from imgopt.gui import icon
from imgopt.gui.runner import (
    Row,
    Runner,
    State,
    preset_values,
    presets,
    run_options,
    size_text,
)
from imgopt.settings import FORMATS

NAME = "imgopt"
NO_PRESET = "No preset"
ENCODER, VISUAL = "Encoder quality", "Visual quality"   # what the quality slider sets: -q or -Q
RANGES = {ENCODER: (0, 100), VISUAL: (30, 95)}
VISUAL_TIP = "Target SSIMULACRA2 score: 90 visually lossless, 80 high, 70 medium, 50 low"
TOP = 84        # height of the controls area
BOTTOM = 30     # height of the footer


class Column(NamedTuple):
    ident: str
    title: str
    width: int
    right: bool     # right-aligned, in a monospaced-digit font
    key: Callable[[Row], Any]   # for sorting


COLUMNS = [
    Column("file", "File", 300, False, lambda r: os.path.basename(r.path).lower()),
    Column("before", "Before", 90, True, lambda r: r.before),
    Column("after", "After", 90, True, lambda r: -1 if r.after is None else r.after),
    Column("saved", "Saved", 70, True, lambda r: -1000.0 if r.saved is None else r.saved),
    Column("status", "Status", 260, False, lambda r: r.status),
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
    AppHelper.runEventLoop()   # logs Python exceptions in callbacks instead of crashing
    return 0


def _name_app() -> None:
    """Show imgopt, not Python, as the menu bar's app name: the process is
    python (also when started from the app made by --make-app, whose
    executable is a script running python), so its bundle is Python's."""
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
    """The window's content view: accepts files dropped outside the table
    (which takes its own drops, to highlight itself)."""

    controller = None

    def draggingEntered_(self, info):
        return NSDragOperationCopy if _dropped_paths(info) else NSDragOperationNone

    def performDragOperation_(self, info):
        paths = _dropped_paths(info)
        if paths and self.controller is not None:
            self.controller.add(paths)
        return bool(paths)


class Controller(NSObject):
    """App delegate, window delegate, and the table's data source and
    delegate."""

    def init(self):
        self = objc.super(Controller, self).init()   # noqa: PLW0642 (the Cocoa init pattern)
        if self is None:
            return None
        self.runner = Runner()
        self.order: list[int] = []        # table row -> runner row
        self.sort: tuple[Callable[[Row], Any], bool] | None = None
        self.shown: set[str] = set()      # messages already shown
        self.pending: list[tuple[str, str]] = []   # alerts to show
        self.quitting = False
        self.window = None
        return self

    # building the window

    @objc.python_method
    def build(self) -> None:
        w, h = 900, 560
        style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
                 | NSWindowStyleMaskResizable)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, w, h), style, NSBackingStoreBuffered, False)
        self.window.setTitle_(NAME)
        self.window.setMinSize_((640, 320))
        self.window.setDelegate_(self)
        content = DropView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        content.controller = self
        content.registerForDraggedTypes_([NSPasteboardTypeFileURL])
        self.window.setContentView_(content)

        self.preset = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 160, 26), False)
        self.preset.setTarget_(self)
        self.preset.setAction_("presetChanged:")
        self.lossy = NSButton.checkboxWithTitle_target_action_("Lossy", None, None)
        self.lossy.setToolTip_("Allow lossy compression, also for conversions")
        self.quality_mode = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 140, 26), False)
        self.quality_mode.addItemsWithTitles_([ENCODER, VISUAL])
        self.quality_mode.setTarget_(self)
        self.quality_mode.setAction_("qualityModeChanged:")
        self.mode = ENCODER
        self.qualities = {ENCODER: 80, VISUAL: 80}   # each mode keeps its own value
        self.lossy_before = False   # the Lossy checkbox before visual mode checked it
        self.quality = NSSlider.sliderWithValue_minValue_maxValue_target_action_(80, 0, 100, self, "qualityChanged:")
        self.quality.setFrameSize_((120, 20))
        self.quality.widthAnchor().constraintEqualToConstant_(120).setActive_(True)
        self.quality_label = NSTextField.labelWithString_("80")
        self.quality_label.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(0, 0))
        self.quality_label.widthAnchor().constraintEqualToConstant_(28).setActive_(True)
        self.max = NSButton.checkboxWithTitle_target_action_("Max effort", None, None)
        self.max.setToolTip_("Slowest, strongest settings")
        self.keep_meta = NSButton.checkboxWithTitle_target_action_("Keep metadata", None, None)
        self.keep_meta.setToolTip_("Keep EXIF, XMP and comments (colour profiles and JPEG rotation are always kept)")
        self.formats = NSSegmentedControl.segmentedControlWithLabels_trackingMode_target_action_(
            list(FORMATS), NSSegmentSwitchTrackingSelectAny, self, "formatsChanged:")
        self.formats.setToolTip_("Also try these formats; the smallest file is written next to the original")
        self.replace = NSButton.checkboxWithTitle_target_action_("Replace originals", None, None)
        self.replace.setToolTip_("When another format wins, move the original to the Trash")
        self.dry_run = NSButton.checkboxWithTitle_target_action_("Dry run", None, None)
        self.dry_run.setToolTip_("Only show what would be saved; change nothing")
        self.stop_button = NSButton.buttonWithTitle_target_action_("Stop", self, "stop:")
        self.clear_button = NSButton.buttonWithTitle_target_action_("Clear", self, "clear:")
        self.clear_button.setToolTip_("Remove finished files from the list")

        row1 = [NSTextField.labelWithString_("Preset:"), self.preset, self.lossy,
                self.quality_mode, self.quality, self.quality_label,
                self.max, self.keep_meta]
        row2 = [NSTextField.labelWithString_("Try formats:"), self.formats, self.replace, self.dry_run]
        self._stack(content, row1, [], h - 40, w)
        self._stack(content, row2, [self.clear_button, self.stop_button], h - 74, w)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, BOTTOM, w, h - TOP - BOTTOM))
        scroll.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(0)
        self.table = self._table()
        scroll.setDocumentView_(self.table)
        content.addSubview_(scroll)

        self.hint = NSTextField.labelWithString_("Drop images or folders here")
        self.hint.setFont_(NSFont.systemFontOfSize_(18))
        self.hint.setTextColor_(NSColor.tertiaryLabelColor())
        self.hint.sizeToFit()
        hw, hh = self.hint.frame().size
        self.hint.setFrame_(NSMakeRect((w - hw) / 2, BOTTOM + (h - TOP - BOTTOM - hh) / 2, hw, hh))
        self.hint.setAutoresizingMask_(NSViewMinXMargin | NSViewMaxXMargin | NSViewMinYMargin | NSViewMaxYMargin)
        content.addSubview_(self.hint)   # on top of the table; drops on it reach the content view

        self.footer = NSTextField.labelWithString_("")
        self.footer.setFrame_(NSMakeRect(16, 7, w - 32, 17))
        self.footer.setAutoresizingMask_(NSViewWidthSizable | NSViewMaxYMargin)
        self.footer.setTextColor_(NSColor.secondaryLabelColor())
        self.footer.setLineBreakMode_(NSLineBreakByTruncatingMiddle)
        content.addSubview_(self.footer)

        self._load_presets()
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.1, self, "tick:", None, True)
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)   # also while scrolling
        self.update()

    @objc.python_method
    def _stack(self, content: NSView, leading: list, trailing: list, y: float, width: float) -> None:
        stack = NSStackView.alloc().initWithFrame_(NSMakeRect(16, y, width - 32, 28))
        stack.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
        stack.setSpacing_(8)
        for view in leading:
            stack.addView_inGravity_(view, NSStackViewGravityLeading)
        for view in trailing:
            stack.addView_inGravity_(view, NSStackViewGravityTrailing)
        content.addSubview_(stack)

    @objc.python_method
    def _table(self) -> NSTableView:
        table = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 900, 400))
        for c in COLUMNS:
            column = NSTableColumn.alloc().initWithIdentifier_(c.ident)
            column.setTitle_(c.title)
            column.setWidth_(c.width)
            column.setSortDescriptorPrototype_(NSSortDescriptor.sortDescriptorWithKey_ascending_(c.ident, True))
            if c.right:
                column.headerCell().setAlignment_(NSTextAlignmentRight)
            table.addTableColumn_(column)
        table.setUsesAlternatingRowBackgroundColors_(True)
        table.setAllowsMultipleSelection_(True)
        table.setRowHeight_(20)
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
        self.mode = ENCODER   # without restoring Lossy: it is set here
        self.lossy.setState_(values["lossy"])
        self._set_mode(ENCODER if visual is None else VISUAL)
        self.max.setState_(values["max"])
        self.keep_meta.setState_(values["keep_meta"])
        for i, fmt in enumerate(FORMATS):
            self.formats.setSelected_forSegment_(fmt in values["best"], i)
        self.replace.setState_(values["replace"])
        self.formatsChanged_(None)

    @objc.python_method
    def _controls(self) -> dict[str, Any]:
        return {
            "lossy": bool(self.lossy.state()),
            "quality": self.qualities[ENCODER],
            "perception_quality": self.qualities[VISUAL] if self.mode == VISUAL else None,
            "max": bool(self.max.state()),
            "keep_meta": bool(self.keep_meta.state()),
            "best": [fmt for i, fmt in enumerate(FORMATS) if self.formats.isSelectedForSegment_(i)],
            "replace": bool(self.replace.state()),
        }

    def qualityChanged_(self, sender):
        self.qualities[self.mode] = int(self.quality.intValue())
        self.quality_label.setStringValue_(str(self.quality.intValue()))

    def qualityModeChanged_(self, sender):
        self._set_mode(self.quality_mode.titleOfSelectedItem())

    @objc.python_method
    def _set_mode(self, mode: str) -> None:
        """Make the slider set MODE's quality. Visual quality implies lossy:
        Lossy is checked and disabled while in it, and restored after."""
        visual = mode == VISUAL
        if visual and self.mode != VISUAL:
            self.lossy_before = bool(self.lossy.state())
        elif not visual and self.mode == VISUAL:
            self.lossy.setState_(self.lossy_before)
        self.mode = mode
        self.quality_mode.selectItemWithTitle_(mode)
        lo, hi = RANGES[mode]
        self.quality.setMinValue_(lo)
        self.quality.setMaxValue_(hi)
        self.quality.setIntValue_(self.qualities[mode])
        tip = VISUAL_TIP if visual else "Encoder quality for lossy encodes"
        self.quality.setToolTip_(tip)
        self.quality_mode.setToolTip_(tip)
        if visual:
            self.lossy.setState_(True)
        self.lossy.setEnabled_(not visual)
        self.qualityChanged_(None)

    def formatsChanged_(self, sender):
        self.replace.setEnabled_(any(self.formats.isSelectedForSegment_(i) for i in range(len(FORMATS))))

    # adding files

    @objc.python_method
    def add(self, paths: list[str]) -> None:
        try:
            options = run_options(self._preset(), self._controls(), bool(self.dry_run.state()))
        except ValueError as e:
            self._alert("The config file can't be used", str(e))
            return
        self.runner.submit(paths, options)
        self.update()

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

    def stop_(self, sender):
        self.runner.stop()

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
        urls = []
        for i in indexes:
            row = self.runner.rows[self.order[i]]
            r = row.result
            # the converted copy if there is one: the original may be in the Trash
            path = r.converted if r and r.converted and os.path.exists(r.converted) else row.path
            if os.path.exists(path):
                urls.append(NSURL.fileURLWithPath_(path))
        if urls:
            NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_(urls)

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
            rows = NSMutableIndexSet.indexSet()
            for r in changed:
                rows.addIndex_(position[r])
            columns = NSMutableIndexSet.indexSetWithIndexesInRange_((0, len(COLUMNS)))
            self.table.reloadDataForRowIndexes_columnIndexes_(rows, columns)
        if changed or messages or self.quitting:
            self.update()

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
        self.hint.setHidden_(bool(self.runner.rows))
        self.stop_button.setEnabled_(running)
        text = self.runner.summary()
        if self.quitting:
            text = "Stopping… " + text
        self.footer.setStringValue_(text)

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
            cell = NSTableCellView.alloc().initWithFrame_(NSMakeRect(0, 0, column.width(), 20))
            cell.setIdentifier_(ident)
            label = NSTextField.labelWithString_("")
            label.setFrame_(NSMakeRect(2, 2, column.width() - 4, 16))
            label.setAutoresizingMask_(NSViewWidthSizable)
            label.setLineBreakMode_(NSLineBreakByTruncatingMiddle)
            if BY_IDENT[ident].right:
                label.setAlignment_(NSTextAlignmentRight)
                label.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(0, 0))
            cell.addSubview_(label)
            cell.setTextField_(label)
        row = self.runner.rows[self.order[i]]
        text, tip, color = _cell(ident, row)
        cell.textField().setStringValue_(text)
        cell.textField().setToolTip_(tip)
        cell.textField().setTextColor_(color)
        return cell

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


def _cell(ident: str, row: Row) -> tuple[str, str | None, Any]:
    """Text, tooltip and colour of ROW's cell in column IDENT."""
    failed = row.result is not None and not row.result.ok
    color = NSColor.labelColor()
    if failed:
        color = NSColor.systemRedColor()
    elif row.state in (State.WAITING, State.STOPPED):
        color = NSColor.secondaryLabelColor()
    match ident:
        case "file":
            return os.path.basename(row.path), row.path, color
        case "before":
            return size_text(row.before), None, color
        case "after":
            return ("" if row.after is None else size_text(row.after)), None, color
        case "saved":
            saved = row.saved
            return ("" if saved is None else "–" if saved <= 0 else f"{saved:.1f}%"), None, color
    warnings = row.warnings
    text = ("⚠ " if warnings else "") + row.status
    return text, "\n".join(warnings) or None, color

