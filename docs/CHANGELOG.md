# Changelog

## Unreleased

### Added
- `--check-tools`: show which tools are installed, their versions and paths; exit status 1 if one is missing.
- `--make-app APP`: create a macOS app with a window to drop images and folders on (or the Dock icon). A table shows each file's sizes, saving and result as it finishes, sortable; controls for preset, lossy, quality, max effort, keep metadata, formats to try, replace originals and dry run; Stop; totals. Presets come from the usual config file; `XDG_CONFIG_HOME` at the time the app is made is its fallback. Also `python -m imgopt.gui` and `imgopt-gui`. Built with PyObjC (already a dependency).
- API: `optimize_all(..., progress=...)`: called as each file moves on, with `(path, step)` ("optimizing", "trying avif", …; `None` when done). A step towards a GUI app.

### Changed
- `--install` is now `--install-tools`. It uses Homebrew when MacPorts isn't there (svgo as a formula, no npm, no sudo); with neither it lists the missing tools and where to get them. Tools in Homebrew's directories are found too, after MacPorts' (also from apps and droplets).
- Python 3.11 is enough; 3.13 was required before.
- API: `optimize_all()` returns an iterator instead of a list. It yields each `Result` as soon as its file is done, in the order the files finish (no longer the order found). It is a generator (typed `Generator[Result, None, None]`), so `close()` stops it; files are processed only as it is consumed; use `list(optimize_all(...))` for the old behaviour. Options and paths are still checked by the call itself. Leaving the loop early drops the files not started yet.
- API: `best`, `exclude` and `also` take collections of format names (`best=["avif", "webp"]`), typed `Collection[Literal[...]]`; strings like `"avif,webp"` now raise `ValueError`.
- Files are replaced by writing a temporary file next to them (`NAME.imgopt-tmp`) and renaming it, instead of overwriting their contents. Permissions are kept, but the file gets a new inode: other hard links keep the old contents, and extended attributes (Finder tags) are not carried over.
- SIGTERM and SIGHUP stop the run cleanly like Ctrl-C (exit status 130).

### Fixed
- A failed or killed write (full disk, I/O error, SIGTERM) could leave the original truncated. The original now stays whole until the new file is complete.

## 0.7.0 — 2026-11-13

### Added
- `--best`/`--also` formats `png`, `jpg` (or `jpeg`) and `gif`; `-b all` now means all six. To PNG: lossless (animated GIF → APNG), optimized like any PNG, with pngquant under `-l`. To JPEG: only with `-l`, only for images without transparency. To GIF: lossless if the image has ≤ 256 colours and no partial transparency (verified by decoding), else with `-l`, quantized with dithering. A JPEG's EXIF rotation is applied to the pixels of these. A file's own format is never tried.
- GIF → AVIF (first frame).
- `--best` with `--max`: JPEGs are also encoded losslessly from their pixels as AVIF and WebP; can win for screenshots and graphics saved as JPEG.
- A status line at the bottom of the terminal shows the files being processed and what is being tried for each (optimizing, trying avif, …), when stderr is a terminal.

### Changed
- Pillow is now a runtime dependency (for conversions to PNG, JPEG and GIF).
- `-b all` and `-x` alone (implying all) now also try PNG, JPEG and GIF; use e.g. `-b all,-png,-jpg,-gif` for the old set.

## 0.6.0 — 2026-11-13

### Added
- `--make-droplet APP`: create a macOS app (AppleScript droplet) that optimizes the images and folders dropped on it, with the preset (`-p`) and config file (`-c`) given when it was made. It shows a notification with the summary, or a dialog if files couldn't be written; output goes to `~/Library/Logs/imgopt-droplet.log`.

## 0.5.0 — 2026-11-13

### Added
- Use as a library: `imgopt.optimize(path, **options)` and `imgopt.optimize_all(paths, **options)`, returning `Result`s (sizes, converted copy, extra copies, warnings). Options are the long option names, typed and documented once in `imgopt.Options` (a `TypedDict`, so IDEs show and check them); the config file is only read when `preset=` or `config=` is given. Ships `py.typed`.
- `-V`, `--version`.

### Changed
- Warnings go through the `imgopt` logger; the command line prints them as before.
- The version is kept in `src/imgopt/__init__.py` (read by the build) and has the release date appended, e.g. `0.5.0.20261113`.
- `optimize.py` renamed to `optimizers.py`, so `imgopt.optimize` can be the function.

### Fixed
- A file reached twice (`imgopt img img/a.png`, or hard links within a folder) was processed by two parallel jobs, one of which could read it while the other rewrote it. Each file is now processed once.

## 0.4.1 — 2026-11-13

### Removed
- The bash version `imgopt.sh`; it is in the history (0.1.x) if needed.

### Changed
- Internal cleanup, no change in behaviour: building the settings and `--show-config` moved from `cli.py` to `config.py`.

## 0.4.0 — 2026-11-13

### Added
- Config file `$XDG_CONFIG_HOME/imgopt/config.toml` (default `~/.config/imgopt/config.toml`), TOML: defaults for the options by long name, and named presets in `[preset.NAME]` tables.
- `-p`, `--preset NAME`: use a preset. Order of precedence: built-in defaults, config file, preset, command line.
- `-c`, `--config FILE`: use another config file.
- `--show-config`: print the settings in force as TOML, with where each value comes from.
- `--no-lossy`, `--no-max`, `--no-keep-meta`, `--no-replace`, `--no-keep-dates`: turn off what a config file sets.
- `none` for `-b`/`-a`, to clear a list set in a config file.

### Changed
- Exit status 2 also covers config file errors.

## 0.3.1 — 2026-11-12

### Changed
- Moving originals to the Trash (`--replace`) uses Send2Trash with macOS's own Trash API instead of `/usr/bin/trash` with a manual `~/.Trash` fallback. Files on other volumes go to that volume's Trash, name clashes are handled, and Finder's "Put Back" works.
- EXIF orientation is read and written with exiv2 instead of Pillow plus hand-written JPEG segment code. Output is unchanged apart from a few bytes; Pillow is now only needed for the tests.

### Fixed
- Piping the output into e.g. `head` could still print a BrokenPipeError at exit.

## 0.3.0 — 2026-11-12

### Changed
- Rotated JPEGs no longer keep all their metadata: EXIF, XMP and comments are stripped as for other files, and only the orientation tag is written back (via Pillow). Conversions of them (AVIF, WebP, JPEG XL) keep just the orientation too. GPS and camera data no longer leak from phone photos.

### Added
- `-d`, `--keep-dates`: keep modification (and access) dates; converted copies get the original's.
- Progress counter `[done/total]` on each line when output goes to a terminal.

### Fixed
- Piping the output into e.g. `head` no longer prints a BrokenPipeError.

## 0.2.0 — 2026-11-12

Rewritten in Python (3.13+, managed with uv). On the test images it produces the same files as the bash version 0.1.1, except JPEGs, which mozjpeg makes smaller.

### Changed
- Usage errors exit with 2 (was 1).
- Warnings show paths without a leading `./`.
- A conversion is only used if its encoder exits successfully.
- A symlinked folder named on the command line is processed; symlinks inside folders are still skipped.

### Fixed
- An unreadable file is reported and sets exit status 1 instead of being skipped silently.

### Added
- Lossless JPEG optimization with mozjpeg (Python module `mozjpeg-lossless-optimization`) alongside jpegtran; the smallest result wins. About 1–2% smaller JPEGs, pixels unchanged; JPEG runs take about twice as long. JPEGs are optimized even without MacPorts.
- pytest suite with stand-in tools, plus a smoke test with the real tools.
- `docs/` with README, CHANGELOG and HANDOFF.

## 0.1.1 — 2026-11-12

Bash version, cleanup and fixes.

### Fixed
- JPEG XL conversions kept EXIF/XMP (including GPS) without `-k`.
- Ctrl-C during an in-place write was lost, and the worker carried on.
- Exit status was always 0; now 1 on write or path errors, 130 on Ctrl-C.
- `-q 08` and `-j 08` failed (read as octal).
- With `-l`, `-a` copies were made from the already lossy file.

### Changed
- `-a` copies are written before `--replace` moves the original to the Trash (they were skipped).
- `-b` and `-a` can be repeated; the lists add up.
- Short flags can be bundled (`-nl`), values given as `--opt=value`.
- The summary reports originals kept next to converted copies; dry runs say "would save".

## 0.1.0 — 2026-11-12

First committed bash version, `imgopt.sh`.

### Fixed
- Rotated JPEGs lost their EXIF orientation and displayed sideways; they now keep their metadata.
- `--replace` trashed the original after re-encoding it in place, and even when writing the converted file failed.
- Parallel jobs could overwrite each other's converted files (`photo.png` and `photo.jpg` both → `photo.avif`).
- The report didn't show that an original was also re-encoded in place next to its conversion.
