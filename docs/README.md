# imgopt

ImageOptim-style image optimizer for macOS, built on current command-line tools from MacPorts. Optimizes PNG, JPEG, GIF and SVG in place, lossless by default, and can convert to AVIF, WebP or JPEG XL.

- A file is only replaced if the result is smaller; converted files never overwrite existing ones.
- Metadata (EXIF, XMP, comments) is stripped by default; colour profiles and the rotation of JPEGs are kept, so photos still display the right way up.
- `--replace` moves originals to the Trash, so they can be put back from Finder.

## Install

Requires macOS 14+, Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install .           # puts `imgopt` on your PATH
imgopt --install            # installs the image tools via MacPorts (asks for sudo)
```

| Format | Lossless (default) | Lossy (`-l`) |
| --- | --- | --- |
| PNG | oxipng | pngquant, then oxipng |
| JPEG | jpegtran (libjpeg-turbo) and mozjpeg (bundled Python module), smaller wins | cjpegli if present, else jpegoptim; then as lossless |
| GIF | gifsicle | gifsicle `--lossy` |
| SVG | svgo (via npm) | same |
| AVIF / WebP / JPEG XL | avifenc, cwebp / gif2webp, cjxl | same, at `-q` |

Missing tools are reported and their formats skipped. mozjpeg comes with the Python package, so JPEGs are optimized even without MacPorts.

## Usage

```sh
imgopt -n ~/Pictures/web                 # preview lossless savings
imgopt -s 3 ~/Pictures/web               # optimize, only files shrinking >= 3%
imgopt -n -l -b all ~/Pictures/web       # preview smallest modern format, lossy
imgopt -l -b all --replace photos/       # smallest format wins, originals to Trash
imgopt -a webp,avif img/                 # also write WebP and AVIF copies
```

| Option | What it does |
| --- | --- |
| `-l`, `-q N` | Allow lossy compression; quality 0–100, default 80 |
| `-m` | Slowest, strongest settings |
| `-k` | Keep all metadata |
| `-d` | Keep modification dates; converted copies get the original's date |
| `-b LIST` | Also try avif, webp, jxl (or `all`); the smallest is written next to the original |
| `-x LIST` | Leave formats out of `-b` (same as `-b all,-jxl`) |
| `--replace` | With `-b`: move the original to the Trash when another format wins |
| `-a LIST` | Always write extra copies in these formats |
| `-s PCT` | Leave a file untouched unless it shrinks by at least PCT % |
| `-n` | Dry run: only report savings |
| `-j N` | Parallel jobs, default = CPU count |
| `--install` | Install or upgrade the tools via MacPorts, svgo via npm |

Without `-l`, `-b` only converts losslessly (e.g. JPEG → JXL, about 20% smaller). With `-l`, quality scales differ per encoder; check results before using `--replace`.

In a terminal, each line starts with a `[done/total]` counter. Symlinks are not followed; `.git`, `node_modules` and Trash folders are skipped. Exit status is 0 on success, 1 if a file couldn't be written or a path doesn't exist, 2 on usage errors and 130 on Ctrl-C.

## Development

```sh
uv sync --extra dev
uv run pytest                # stand-in tools; real-tool smoke tests run if installed
uv run pytest -m 'not real'  # stand-in tools only
```

See [HANDOFF.md](HANDOFF.md) for background, design decisions and known limitations, and [CHANGELOG.md](CHANGELOG.md) for changes.
