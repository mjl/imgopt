# imgopt

ImageOptim-style image optimizer for macOS, built on current command-line tools from MacPorts or Homebrew. Optimizes PNG, JPEG, GIF and SVG in place, lossless by default, and can convert to AVIF, WebP or JPEG XL.

- A file is only replaced if the result is smaller; converted files never overwrite existing ones.
- Files are replaced atomically (written under a temporary name, then renamed), so an original is never left half-written. Permissions are kept; other hard links to the file keep the old contents, and extended attributes are not carried over. Read-only files are left alone.
- Metadata (EXIF, XMP, comments) is stripped by default; colour profiles and the rotation of JPEGs are kept, so photos still display the right way up.
- `--replace` moves originals to the Trash, so they can be put back from Finder.

> [!WARNING]
> This is a personal tool, written as a replacement for the no longer maintained [ImageOptim](https://imageoptim.com/mac). It works for me on my Macs; it may not work for you. It rewrites your image files in place: **use at your own risk**, and keep a backup. Issues and pull requests are welcome, but there is no support.

imgopt was written with the help of Claude Opus 5.5.

## Install

Requires macOS 14+, Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/mjl/imgopt   # puts `imgopt` on your PATH
imgopt --install-tools      # installs the image tools via MacPorts (asks for sudo) or Homebrew
imgopt --check-tools        # shows which are installed, versions and paths
```

| Format | Lossless (default) | Lossy (`-l`) |
| --- | --- | --- |
| PNG | oxipng | pngquant, then oxipng |
| JPEG | jpegtran (libjpeg-turbo) and mozjpeg (bundled Python module), smaller wins | cjpegli if present, else jpegoptim; then as lossless |
| GIF | gifsicle | gifsicle `--lossy` |
| SVG | svgo (npm with MacPorts, formula with Homebrew) | same |
| AVIF / WebP / JPEG XL | avifenc, cwebp / gif2webp, cjxl | same, at `-q` |

Missing tools are reported and their formats skipped. mozjpeg comes with the Python package, so JPEGs are optimized even without MacPorts.

## Usage

```sh
imgopt -n ~/Pictures/web                 # preview lossless savings
imgopt -s 3 ~/Pictures/web               # optimize, only files shrinking >= 3%
imgopt -n -l -b all ~/Pictures/web       # preview smallest modern format, lossy
imgopt -l -b all --replace photos/       # smallest format wins, originals to Trash
imgopt -n -Q 80 -b all photos/           # smallest format at equal visual quality
imgopt -a webp,avif img/                 # also write WebP and AVIF copies
```

| Option | What it does |
| --- | --- |
| `-l`, `-q N` | Allow lossy compression; quality 0–100, default 80 |
| `-Q N` | Instead of `-q`, use the lowest quality whose result reaches SSIMULACRA2 score N (30–95); implies `-l`. `-Q off` turns it off |
| `-m` | Slowest, strongest settings |
| `-k` | Keep all metadata |
| `-d` | Keep modification dates; converted copies get the original's date |
| `-b LIST` | Also try avif, webp, jxl, png, jpg, gif (or `all`); the smallest is written next to the original |
| `-x LIST` | Leave formats out of `-b` (same as `-b all,-jxl`) |
| `--replace` | With `-b`: move the original to the Trash when another format wins |
| `-a LIST` | Always write extra copies in these formats |
| `-s PCT` | Leave a file untouched unless it shrinks by at least PCT % |
| `-n` | Dry run: only report savings |
| `-j N` | Parallel jobs, default = CPU count (half that with `-m`) |
| `--install-tools` | Install or upgrade the tools via MacPorts (svgo via npm) or else Homebrew; without either, list the missing tools and where to get them |
| `--check-tools` | Show each tool's status, version and path; exit status 1 if one is missing (optional `cjpegli` aside) |
| `-p NAME` | Use a preset from the config file |
| `-c FILE` | Read this config file instead of the default |
| `-V` | Show the version |
| `--show-config` | Show the settings in force and where each comes from |

Every option has a long name (`--lossy`, `--quality`, …); yes/no options also have a `--no-` form (`--no-lossy`) to turn off what a config file sets. `-b none` and `-a none` clear a list.

Without `-l`, `-b` only converts losslessly (e.g. JPEG → JXL, about 20% smaller). Conversion to JPEG needs `-l` and an image without transparency; to GIF is lossless only for images with at most 256 colours and no partial transparency, else needs `-l`. An animated GIF becomes an APNG, or its first frame for AVIF and JPEG. With `-m`, `-b` also encodes a JPEG's pixels losslessly as AVIF and WebP, which can win for screenshots and graphics saved as JPEG. With `-l`, quality scales differ per encoder; check results before using `--replace`.

### Visual quality (`-Q`)

`-q 80` means something different to each encoder, so `-l -b` tends to pick the format that degrades most. With `-Q N` each lossy encode (pngquant, cjpegli/jpegoptim, gifsicle `--lossy`, and every lossy conversion) is tried at several qualities: the result is decoded and scored with [SSIMULACRA2](https://github.com/cloudinary/ssimulacra2) against the source, and the smallest one reaching N is kept. Rough scale: 90 visually lossless, 80 high, 70 medium, 50 low. The score is relative to the source, which may already be lossy: `-Q 90` on a mediocre JPEG keeps its artefacts, it doesn't undo them.

The chosen quality and score are shown after the file name, e.g. `[q57 ≈80.4]` or `[jpg -> avif: photo.avif, q40 ≈80.9]`; `[lossless]` if the smallest result reaching N has the source's pixels (e.g. pngquant can't reach N on a photo). If even quality 100 misses N, that encode is dropped: the file only gets its lossless optimizations, and that format isn't a candidate (`[-Q 80 not reached]`). Animated images and images under 8×8 pixels can't be scored and use `-q` (`[q80, not scored: animated]`). It is slower: up to 7 encodes per lossy step. JPEG XL needs `djxl` (part of libjxl, installed with `cjxl`) to be scored.

In a terminal, each line starts with a `[done/total]` counter. Symlinks are not followed; `.git`, `node_modules` and Trash folders are skipped. Exit status is 0 on success, 1 if a file couldn't be written or a path doesn't exist, 2 on usage errors and 130 on Ctrl-C, SIGTERM or SIGHUP.

## App

```sh
imgopt --make-app ~/Applications/imgopt
```

This creates an app with a window to drop images and folders on (or on its Dock icon, or File → Open). A list shows each file with a thumbnail, its size before and after, the saving and the result (optimized, converted to another format, no gain, failed) as it finishes; click a column header to sort, double-click a row to show the file in Finder, ⌘+ and ⌘− to zoom the list. The banner at the top shows the total saved; the footer how far the list is.

The controls above the table set the options for the next drop: preset, lossy and quality (encoder quality `-q`, or visual quality `-Q`, which implies lossy), max effort, keep metadata, the formats to try, replacing originals, and dry run. Choosing a preset sets the controls to its values; options without a control (min-saving, also, keep-dates) come from the preset and the config file. Drops are processed one after another; Stop drops the waiting files, and files being processed finish. Warnings that aren't about one file, such as missing tools, are shown once in an alert.

Like the droplet, the app runs the imgopt installation it was made with, so make it from the installed `imgopt`. It reads the same config file as the command line; since apps started from Finder don't get the shell's environment, an `XDG_CONFIG_HOME` set when the app is made is written into it as the fallback (make the app again if that changes); one set when the app starts takes precedence. The preset list is read when the window opens. Its log is `~/Library/Logs/imgopt-app.log`. Without making an app: `python -m imgopt.gui [FILE|DIR ...]`, or `imgopt-gui`.

## Droplet

```sh
imgopt --make-droplet ~/Desktop/Optimize                  # plain lossless
imgopt --make-droplet ~/Desktop/"For Web" -p for-web      # with a preset
```

This creates an app to drag images and folders onto, in Finder or the Dock. When done it shows a notification with the savings, or a dialog with a "Show Log" button if some files couldn't be written; the full output is in `~/Library/Logs/imgopt-droplet.log`. Other options go into a preset (see Configuration).

The droplet runs the imgopt installation it was made with, so make it from the installed `imgopt` (see Install), not from a development checkout, and make it again if you move that installation.

## Use from Python

```python
import imgopt

r = imgopt.optimize("photo.jpg", lossy=True, quality=70, best=["avif", "webp"])
print(r.before, r.after, r.saved, r.converted, r.warnings)

for r in imgopt.optimize_all(["img/", "logo.png"], preset="for-web", jobs=4):
    print(r.path, r.saved)           # each result as soon as its file is done

# what each file is up to
def progress(path, step):            # step: "optimizing", "trying avif", ... None when done
    print(path, step or "done")

results = list(imgopt.optimize_all(["img/"], best=["all"], progress=progress))
```

Keyword options are the long option names with `_` for `-` (`keep_meta=True`, `min_saving=5`); `best`, `exclude` and `also` take collections of format names (`best=["all"]`, `exclude={"jxl"}`). Plus `dry_run=`, `preset=` and `config=`. They are typed and documented in `imgopt.Options`, so IDEs complete and check them. The config file is only read if `preset` or `config` is given. Bad options raise `ValueError`; missing paths raise `FileNotFoundError`. A file that couldn't be written has `ok=False` and the reason in `warnings`. Warnings are also logged to the `imgopt` logger.

`optimize_all()` returns an iterator that yields each result as soon as its file is done, in the order the files finish, so results can be shown while the rest are still running. Files are processed only as it is consumed: use `list()` to get them all at once. It checks the options and paths when called, before any file is touched. Its `progress` callback runs in the worker threads, so it must be thread-safe and quick. Leaving the loop early (or calling `close()`) drops the files not started yet; files already being processed finish any write they started. To stop from another thread (a Stop button) while the loop runs on, pass `cancel=imgopt.Cancel()` and call its `set()`: files not started are dropped, and the image tools running are terminated instead of finishing (they only write temporary files); the files stopped are not yielded.

## Configuration

Defaults for the options can be set in `$XDG_CONFIG_HOME/imgopt/config.toml` (usually `~/.config/imgopt/config.toml`), using their long names. Named presets override them, and the command line overrides both:

```toml
quality = 70
min-saving = 10

[preset.for-web]          # imgopt -p for-web photos/
lossy = true
best = "all"              # or a list: ["avif", "webp"]
exclude = "jxl"

[preset.print]
keep-meta = true
best = "none"             # turn off a default set above
```

Settable: `lossy`, `quality`, `perception-quality` (a number, or `"off"`), `max`, `keep-meta`, `best`, `exclude`, `also`, `replace`, `min-saving`, `keep-dates`, `jobs`. `dry-run` can only be given on the command line. Unknown keys and bad values are errors (exit status 2). `imgopt --show-config` (with `-p` and other options as needed) prints the resulting settings as TOML, each value commented with where it came from.

## Development

```sh
git clone https://github.com/mjl/imgopt && cd imgopt
uv sync --extra dev
uv run pytest                # stand-in tools; real-tool smoke tests run if installed
uv run pytest -m 'not real'  # stand-in tools only
```

See [DESIGN.md](DESIGN.md) for background, design decisions and known limitations, and [CHANGELOG.md](CHANGELOG.md) for changes.

## License

BSD 3-Clause, see [LICENSE](../LICENSE).
