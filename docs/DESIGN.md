# imgopt — design notes

## Purpose and background

`imgopt` is a command-line tool that replaces the ImageOptim Mac app. It optimizes PNG, JPEG, GIF and SVG in place with current tools from MacPorts or Homebrew, and can also convert images between formats (AVIF, WebP, JPEG XL, PNG, JPEG, GIF).

Why ImageOptim was dropped:

- Its last release is 1.9.3, from 29 Oct 2023. Since then the GitHub repo has had only 5 commits: two Xcode build fixes and one Apple Silicon speed fix. None of them updates a bundled tool.
- Inspecting the installed copy showed old bundled tools: gifsicle 1.88 (\~2015; misses the 2023 CVE fixes), jpegoptim 1.4.4 (2016), pngcrush 1.8.10 and a libpng **1.4.5 from 2010**.
- Newer compression isn't available in it: no AVIF, JPEG XL or jpegli.
- No maintained fork exists. One ambitious one (`afanjul/ImageOptim`) has no releases and isn't trustworthy yet.

Alternatives considered: patching the app's bundled tools (possible but fragile and easily undone), rebuilding from source (gains only the speed fix), and the paid apps Zipic and Clop. I chose a script built on MacPorts.

## Overview

`imgopt` is a Python 3.11+ package (`src/imgopt/`), managed with uv. Its dependencies are `mozjpeg-lossless-optimization`, `exiv2` (python-exiv2, for EXIF), Pillow (conversions to PNG, JPEG, GIF) and `send2trash` with `pyobjc-framework-Cocoa` (native Trash, and the app window). The exiv2 wheel needs macOS 14+. It was rewritten from the bash script `imgopt.sh` (removed in 0.4.1; see the 0.1.x commits). On the test images both versions produced byte-identical files, except JPEGs, which mozjpeg makes smaller.

Setup: `uv sync --extra dev`, then `.venv/bin/imgopt` (or `uv run imgopt`). Tests: `uv run pytest`.

**Tools per format**

| Format | Lossless (default) | Lossy (`-l`) | Replaces in ImageOptim |
| --- | --- | --- | --- |
| PNG | oxipng 10 (`-m`: `-o max --zopfli`) | pngquant 3, then oxipng | OptiPNG, PNGCrush, AdvPNG, Zopfli, PNGOUT |
| JPEG | jpegtran (libjpeg-turbo) progressive and baseline, plus mozjpeg via the `mozjpeg-lossless-optimization` Python module; keeps the smallest | cjpegli if present, else jpegoptim `--max` | MozJPEG jpegtran, jpegoptim, Guetzli |
| GIF | gifsicle 1.98 `-O3` | gifsicle `--lossy` | giflossy 1.88 |
| SVG | svgo `--multipass` (via npm) | same | svgo 3.5, svgcleaner |
| AVIF / WebP / JPEG XL | avifenc, cwebp / gif2webp, cjxl | same, at `-q` | not supported |
| Conversion to PNG / JPEG / GIF | Pillow, then the format's optimizers; to GIF only with ≤ 256 colours (verified by decoding); animated GIF → APNG | to JPEG at `-q` (cjpegli or Pillow, opaque images only); to GIF quantized | not supported |

**Options**

| Option | What it does |
| --- | --- |
| `-l`, `-q N` | Allow lossy compression; quality 0–100, default 80 |
| `-Q N` | Instead of `-q`: the lowest quality reaching SSIMULACRA2 score N against the source; implies `-l` |
| `-m` | Slowest, strongest settings |
| `-k` | Keep metadata. The default strips EXIF/XMP/comments but keeps colour profiles |
| `-b LIST` | Also try avif, webp, jxl, png, jpg, gif (or `all`) and keep the smallest file; with `-m` also lossless AVIF/WebP from a JPEG's pixels |
| `-x LIST` | Leave formats out of `-b` (same as `-b all,-jxl`) |
| `--replace` | With `-b`: move the original to the Trash when another format wins |
| `-a LIST` | Always write extra copies in these formats |
| `-s PCT` | Leave a file untouched unless it shrinks by at least PCT % |
| `-n` | Dry run: only report savings |
| `-j N` | Parallel jobs, default = CPU count (half that with `-m`) |
| `--install-tools` | Install or upgrade all tools via MacPorts (svgo via npm), else Homebrew, then check them; without either, list the missing ones |
| `--check-tools` | Show each tool's status, version and path |
| `-p NAME`, `-c FILE`, `--show-config` | Preset from the config file, another config file, show the settings in force |
| `-h` | Help with examples. Running it with no arguments shows a suggested workflow |


## Design decisions

| Decision | Why |
| --- | --- |
| MacPorts first, Homebrew as fallback | MacPorts is what I use; tools stay current through `port upgrade`. Homebrew is supported by `--install-tools` and tool lookup. |
| MozJPEG as a Python module, not a port | The MacPorts package is an old 3.3.1 and can't be installed alongside libjpeg-turbo, which libjxl needs. The `mozjpeg-lossless-optimization` wheel bundles its own mozjpeg. On 12 desktop JPEGs (52 MB) it saved 10.5% vs jpegtran's 9.2%, with identical pixels, but JPEG runs take about twice as long (5 s → 10 s). jpegtran still runs and wins on some files. |
| Other Python modules not used | pyoxipng gives identical output but bundles an older oxipng (9.x vs 10.2) and holds the GIL, so PNGs would run one at a time. imagequant and Pillow (WebP, AVIF) wrap the same libraries as pngquant, cwebp and avifenc, so there is nothing to gain. Pillow is used only where no command-line tool fits: decoding for conversions to PNG, JPEG and GIF (no MacPorts tool writes a PNG from a JPEG keeping its metadata), with the format's usual optimizers run afterwards. scour (SVG) is unmaintained since 2020 and weaker than svgo. |
| Libraries for EXIF and Trash | python-exiv2 replaces hand-written JPEG segment code; pyexiv2 was rejected because its docs say it isn't thread-safe, piexif is unmaintained and `exif` can't add EXIF to a file without any. exiv2's XMP parser is initialised before the worker threads start, as its docs require; 8 threads × 50 files ran without errors. Send2Trash uses `NSFileManager.trashItemAtURL`, the same as Finder. |
| jpegli is optional | It was moved out of libjxl in 0.12.0 (July 2026) into google/jpegli, and MacPorts has no package for it. Without `cjpegli`, lossy JPEG falls back to jpegoptim. |
| Lossless by default | Matches ImageOptim. `-l` is needed for anything lossy, including lossy format conversion. |
| Keep a result only if smaller | Every candidate is compared, and the original is replaced only by a smaller, non-empty result. |
| Strip metadata but keep colour profiles | Matches ImageOptim's privacy behaviour without shifting colours. For rotated JPEGs only the orientation tag is written back, so they still display the right way up without leaking GPS or camera data. |
| Converted files go next to the original | Never overwrites an existing file. `--replace` moves originals to the Trash, so they can be recovered. |
| Files are replaced by rename: written under a temporary name next to the original, synced, then renamed over it | The original is whole at any moment, also on a full disk, a crash or a kill. Permissions are kept; the inode is not, so other hard links keep the old contents and extended attributes are dropped (not needed for web images). Read-only files are left alone. |
| Config file in TOML at `$XDG_CONFIG_HOME/imgopt/` | TOML is read by the standard library (`tomllib`), allows comments, and presets map onto `[preset.NAME]` tables. `~/.config` rather than `~/Library/Application Support`, as usual for command-line tools. Keys are the long option names; values go through the same parsers as the command line. Options the config can set default to `argparse.SUPPRESS`, so only those actually given override it. `dry-run` is left out on purpose. |
| Library API is a thin layer | `optimize()`/`optimize_all()` run the same `pipeline.process_all` as the command line, with options validated like the config file. Library calls don't read the config file unless asked, so results don't depend on whose machine runs them. Warnings go to the `imgopt` logger (the CLI adds a stderr handler) and, through a context variable set in each worker, into that file's `Result`. |
| Droplet as AppleScript compiled by `osacompile` | Needs nothing beyond macOS, can be generated per preset, and stays ad-hoc signed because the bundle isn't changed afterwards. It runs `sys.executable -m imgopt` of the installation that made it, so it doesn't depend on the PATH apps get. The shell command is in Python (`droplet.command`) and tested by running it, without AppleScript. |
| App window in PyObjC, launched by a script bundle | PyObjC is already a dependency (send2trash), reaches all of AppKit, and lets the window call `optimize_all` in-process with a progress callback: no second language and no machine-readable CLI output to parse. SwiftUI isn't reachable from Python; a Swift app running the CLI would still need the uv and MacPorts installs. The bundle's executable `exec`s this installation's Python, so the app isn't self-contained; bundling Python, the tools and their libraries (py2app plus relinking, signing) is only worth it for distribution. Since the process is python, `gui/window.py` sets the menu name and icon itself and turns off AppKit's opening of command-line arguments. |
| Python, not bash | The bash version needed an awk EXIF parser, worker re-execution through `xargs` and signal tricks, and had no tests. Python makes these plain code with pytest coverage, and is needed anyway for the equal-quality search (`-Q`). |

## How it works

| Module | Role |
| --- | --- |
| `cli.py` | Options, help text, output; warnings to stderr |
| `config.py` | Config file (TOML) and presets: loading, validation, precedence, `--show-config` |
| `options.py` | Option value parsing shared by the command line and the config file |
| `files.py` | Finding images, atomic replacement of files, atomic no-clobber placement, Trash (Send2Trash) |
| `pipeline.py` | `process_all` runs the files in a thread pool; `process` does one: optimize, convert, apply thresholds, write results |
| `optimizers.py` | Per-format tool chains; `Best` keeps the smallest result |
| `convert.py` | Format conversion: AVIF, WebP, JPEG XL via their encoders; PNG, JPEG, GIF via Pillow plus the optimizers |
| `exif.py` | Reads a JPEG's EXIF orientation and replaces its EXIF with just that tag, image data untouched (exiv2) |
| `tools.py` | Finds tools (MacPorts, then Homebrew dirs first) and runs them quietly |
| `report.py` | Warnings (the `imgopt` logger, also collected per file), `Result`, progress lines, the status line (`Status`, fed by `step()` from the workers) and summary |
| `api.py` | Library use: `imgopt.optimize()` and `optimize_all()` (an iterator of results as files finish, with progress; meant for a GUI) |
| `droplet.py` | `--make-droplet`: the AppleScript droplet, compiled with `osacompile` |
| `gui/window.py` | The app window (PyObjC/AppKit): controls, table, drops, menus, alerts; `python -m imgopt.gui` |
| `gui/runner.py` | The window's work without AppKit: a background thread runs each drop through `optimize_all`; rows, totals, presets for the controls |
| `gui/launcher.py` | `--make-app`: an `.app` bundle whose executable is a shell script running `python -m imgopt.gui` |
| `gui/icon.py` | The app icon, drawn with AppKit (Dock, alerts, `.icns`) |
| `gui/views.py` | The window's custom-drawn views: banner, savings ring, drop zone, cards, the list's saved bar and status badge |
| `gui/thumbs.py` | The list's thumbnails, made with Pillow in background threads |
| `perceptual.py` | `-Q`: the quality search, decoding results for scoring, the source as reference |
| `ssimulacra2.py` | SSIMULACRA2 in numpy/scipy (within ~0.6 points of the reference tool); `prepare()` computes the source's side once per image |
| `install.py` | `--install-tools`: detects MacPorts / Homebrew / neither, installs or lists the tools; `--check-tools` |

Each file is processed in a thread; the tools run as subprocesses. A user's file is only replaced if the result is smaller and passes the `-s` threshold: the result is written under a temporary name (`NAME.imgopt-tmp`) and renamed over it. Converted files claim their name atomically (`O_EXCL`), then are written the same way. On Ctrl-C the tools die with the signal, running jobs skip any write they haven't started and finish one they have, and the exit status is 130. SIGTERM and SIGHUP are handled the same way, except that tools already running finish first.

### Visual quality (`-Q`)

Every lossy path already derives its settings from `Settings.quality`, so `perceptual.encode` re-runs the existing code with `quality=q` for different `q`: once as a wrapper around the in-place optimizers (`pipeline._in_place`, each probe on a fresh copy in its own folder, since they change their input and use fixed temp names) and once around `convert.encode` (`pipeline._encode`, for `--best` and `--also`). Each probe is decoded, scored against the source, and the smallest result reaching the target wins. The search starts at 50; after a miss it tries 100 (if that misses too, the target is out of reach), then interpolates between the scores of the nearest probes below and above the target, falling back to bisection, and stops at a result less than 1 point above the target or after 7 probes; usually 3–4. It assumes the score rises with quality, but takes the smallest passing result among all probes, so a non-monotonic encoder still gets a valid one. With `-m`, in-place probes run without it (it only changes oxipng's effort, not the lossy steps' pixels) and the result gets one full-effort lossless pass. If even 100 misses, the encode is dropped; an encode that fails isn't retried at other qualities.

The reference is the source decoded once per file. Conversions see a JPEG turned by its EXIF orientation (as `convert._open` gives them), so their results are decoded turned as a viewer would: avifenc stores the orientation as irot/imir, which Pillow reports as EXIF orientation; cwebp keeps the EXIF; cjxl puts it in the JPEG XL header and djxl applies it. Hence Pillow plus `exif_transpose` for all formats, with `djxl` to PNG first for JPEG XL. The in-place optimizers never turn pixels but may strip the tag, so they are compared as stored. Checked with a rotated JPEG and the MacPorts tools; cjpegli wasn't installed to check.

Not scored, plain `-q` instead: animated images (only the first frame would be compared), images the scorer refuses (under 8×8). SVG is never lossy. Probes run one after another within a file; files still run in parallel.

The scorer is a Python port rather than the reference binary, which MacPorts and Homebrew don't ship. Scoring dominates `-Q`'s run time; scoring downscaled images or sample tiles was tried and rejected, since their error varies too much per image to pick the right quality.

## Testing

- `tests/test_pipeline.py`, `test_cli.py`, `test_config.py`, `test_api.py`, `test_runner.py`, `test_droplet.py` (also `--make-app`), `test_exif.py`: run against stand-in tools (`tests/stub_tool.py`) that log their arguments and shrink files by a set ratio. An autouse fixture points `XDG_CONFIG_HOME` at an empty temp folder, so the real config file is never read.
- Conversions to PNG, JPEG and GIF run real Pillow against the stubs (set to no gain), checking pixel-exactness and transparency rules.
- `tests/test_real_tools.py` (marker `real`): generates a PNG and a JPEG, runs the real tools and checks that every output decodes. It is skipped if the tools are missing.
- Checked by hand on macOS 15 with the MacPorts tools: every tool accepts the flags it's given, Ctrl-C leaves no half-written files or temp folders, and the bash and Python versions produce identical files across 11 option sets.

- The window (`gui/window.py`) has no automated tests; `gui/runner.py` holds its logic and is tested. Checked by hand on macOS 13: window, menus, app name and icon, processing and totals, sorting, alerts, and opening a folder through the app made by `--make-app` (as a Dock drop does).

Still unchecked: `--install-tools` end to end; dragging onto the window and the Dock icon by hand; Stop and Quit while files are running (the runner's stop is tested). Send2Trash was checked separately with a test file in the real Trash; the test suite replaces it with a fake.

## Known limitations and next steps

Known limitations:

- **Lossy `-b` doesn't compare at equal quality with `-q`.** `-q 80` means something slightly different to each encoder, and AVIF tends to win while looking a bit softer. `-Q` fixes this at the cost of several encodes per format.
- **PNG `eXIf` rotation isn't checked.** Only JPEGs get their orientation tag written back after stripping.
- **No jpegli out of the box.** Lossy JPEG uses jpegoptim unless the user builds `cjpegli` from google/jpegli.
- **No fallback when the winning format's file name is taken.** If `photo.avif` already exists, imgopt warns and keeps only the in-place result instead of trying the next-best format.
- **The savings summary counts converted copies as savings.** Without `--replace` it adds a line saying how many originals (and bytes) are still kept.
- **svgcleaner and Guetzli were dropped.** svgo alone handles SVG; jpegli supersedes Guetzli.

Possible next steps, roughly by value:

1. **Skip files already optimized with the same settings.** Re-running on a folder reprocesses everything, which is slow since mozjpeg runs on every JPEG. A cache in `~/Library/Caches/imgopt` keyed by path, size, modification time and settings would make repeat runs nearly instant; `--force` would bypass it.
2. **Fall back to the next-best format** when the winner's file name is taken, instead of giving up on conversion.
3. **Finder Quick Action** for right-click → Optimize. Dragging onto an icon is done (`--make-droplet`); a Quick Action could reuse `droplet.command()` in an Automator workflow.
4. **Optional jpegli build in `--install-tools`** (clone google/jpegli, build with cmake, copy `cjpegli` into PATH). If added, guard against re-encoding already-compressed JPEGs on every `-l` run (e.g. skip if the estimated quality is at or below `-q`); jpegoptim `--max` does this itself.
5. Smaller items: `--json` output for scripting; animated GIF → AVIF (first frame only now); PNG `eXIf` orientation; elapsed time in the status line for single very large files.
6. Run `--install-tools` end to end on a Mac.
