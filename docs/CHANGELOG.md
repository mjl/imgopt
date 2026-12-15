# Changelog

## Unreleased

- Add: `-Q N`, `--perception-quality N`: each lossy encode uses the lowest quality whose result reaches SSIMULACRA2 score N against the source; formats in `-b` are compared at equal visual quality. Config key `perception-quality`, API `perception_quality`; the app's quality slider can set it ("Visual quality").
- Add: API `optimize_all(..., cancel=...)` stops a run from another thread; with `imgopt.Cancel()` the running image tools are terminated at once.
- Change: with `-m`/max effort the default number of parallel jobs is half the CPU count: its tools use several threads each.
- Fix: the app's Stop button waited for the files being processed to finish (minutes with Max effort); it now stops their tools at once. Working files show how long they have been at it. After a stop the button turns into Continue: it runs the stopped files again with the settings as they are then.
- Change: `--check-tools` also checks `djxl` (needed to score JPEG XL with `-Q`).
- Change: new dependencies numpy and scipy (SSIMULACRA2 scoring for `-Q`).
- Change: the app's window is redesigned and larger: a banner with the total saved and a savings ring, the controls on cards (a Quality menu — Lossless, Encoder quality, Visual quality — replaces the Lossy checkbox), a drop zone when the list is empty, thumbnails, a bar for the saving and a coloured badge for each file's status, a progress bar, and a Dock badge with the files left. View → Make Text Bigger/Smaller (⌘+, ⌘−, ⌘0) zooms the list.

- Add: the app's Stop button turns into Redo when the files are done: it runs them again, as they are now, with the settings as they are then. Lossy settings compress again what was compressed already. A converted file runs its original if that was kept; else its converted copy, unless that is WebP, AVIF or JPEG XL, which imgopt doesn't take.
- Add: the app's window shows the version under the tagline.
- Change: the app made by `--make-app` has its own bundle identifier, `at.laubach.imgopt`, instead of Python's `org.python.python` (Dock, privacy permissions); its `Contents/MacOS/python` links to the Python.app of framework builds of Python. Make the app again to get it.

## 1.0 — 2026-11-26

- Add: `--make-app`, a macOS app with a window to drop images on; shows each file's result as it finishes.
- Add: `--check-tools` shows which tools are installed, with versions and paths.
- Add: API `optimize_all(..., progress=...)` reports what each file is up to.
- Change: `--install` is now `--install-tools`, and falls back to Homebrew when MacPorts isn't there.
- Change: Python 3.11 is enough (was 3.13).
- Change: API `optimize_all()` returns an iterator yielding results as files finish; use `list()` for the old behaviour.
- Change: API `best`, `exclude` and `also` take collections of format names, not comma-separated strings.
- Change: SIGTERM and SIGHUP stop the run cleanly, like Ctrl-C.
- Change: files are replaced via a temporary file and rename. Hard links and extended attributes are not kept.
- Fix: a failed or killed write could leave the original truncated.
- Published on GitHub under the BSD 3-Clause license.

## 0.7.0 — 2026-11-13

- Add: `--best`/`--also` can convert to PNG, JPEG and GIF too; `-b all` now means all six formats.
- Add: GIF → AVIF (first frame).
- Add: with `--max`, `--best` also tries lossless AVIF and WebP from a JPEG's pixels.
- Add: status line showing the files in progress and what is being tried.
- Change: Pillow is a runtime dependency.

## 0.6.0 — 2026-11-13

- Add: `--make-droplet`, a macOS app to drop images and folders on, optionally with a preset.

## 0.5.0 — 2026-11-13

- Add: use as a library, `imgopt.optimize()` and `imgopt.optimize_all()`, with typed options.
- Add: `-V`, `--version`.
- Change: warnings go through the `imgopt` logger.
- Fix: a file reached by two paths or hard links was processed twice in parallel.

## 0.4.1 — 2026-11-13

- Remove: the bash version `imgopt.sh`.

## 0.4.0 — 2026-11-13

- Add: config file `~/.config/imgopt/config.toml` with defaults and named presets.
- Add: `-p`/`--preset`, `-c`/`--config` and `--show-config`.
- Add: `--no-…` forms of yes/no options, and `none` for `-b`/`-a`, to undo config settings.

## 0.3.1 — 2026-11-12

- Change: `--replace` uses macOS's own Trash, so "Put Back" works.
- Change: EXIF handled with exiv2.
- Fix: piping into e.g. `head` could still print a BrokenPipeError.

## 0.3.0 — 2026-11-12

- Add: `-d`, `--keep-dates`.
- Add: `[done/total]` progress counter in a terminal.
- Change: rotated JPEGs are stripped like other files, keeping only the orientation tag; no more GPS leaks.
- Fix: piping into e.g. `head` printed a BrokenPipeError.

## 0.2.0 — 2026-11-12

Rewritten in Python.

- Add: lossless JPEG optimization with mozjpeg alongside jpegtran, 1–2% smaller.
- Add: test suite.
- Change: usage errors exit with 2 (was 1).
- Change: a symlinked folder named on the command line is processed.
- Fix: an unreadable file is reported instead of silently skipped.

## 0.1.1 — 2026-11-12

- Change: `-b` and `-a` can be repeated; short flags can be bundled.
- Change: the summary reports originals kept next to converted copies.
- Fix: JPEG XL conversions kept EXIF/XMP without `-k`.
- Fix: exit status was always 0.
- Fix: `-q 08` and `-j 08` were read as octal.
- Fix: with `-l`, `-a` copies were made from the already lossy file.
- Fix: Ctrl-C during a write was lost.

## 0.1.0 — 2026-11-12

First version, as a bash script.

- Fix: rotated JPEGs displayed sideways.
- Fix: `--replace` trashed the original even when writing the converted file failed.
- Fix: parallel jobs could overwrite each other's converted files.
