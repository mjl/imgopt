# imgopt.sh — handoff

Nov 12, 2026 · @Mate

## Purpose and background

`imgopt.sh` is a single bash script that replaces the ImageOptim Mac app. It optimizes PNG, JPEG, GIF and SVG in place with current tools from MacPorts, and can also convert images to AVIF, WebP or JPEG XL.

Why ImageOptim was dropped:

- Its last release is 1.9.3, from 29 Oct 2023. Since then the GitHub repo has had only 5 commits: two Xcode build fixes and one Apple Silicon speed fix. None of them updates a bundled tool.
- Inspecting the installed copy showed old bundled tools: gifsicle 1.88 (\~2015; misses the 2023 CVE fixes), jpegoptim 1.4.4 (2016), pngcrush 1.8.10 and a libpng **1.4.5 from 2010**.
- Newer compression isn't available in it: no AVIF, JPEG XL or jpegli.
- No maintained fork exists. One ambitious one (`afanjul/ImageOptim`) has no releases and isn't trustworthy yet.

Alternatives considered: patching the app's bundled tools (possible but fragile and easily undone), rebuilding from source (gains only the speed fix), and the paid apps Zipic and Clop. The user chose a script built on MacPorts.

## Current state

The script is 424 lines, works with macOS's stock bash 3.2, and has been tested only with stand-in tools (see Testing).

**Tools per format**

| Format | Lossless (default) | Lossy (`-l`) | Replaces in ImageOptim |
| --- | --- | --- | --- |
| PNG | oxipng 10 (`-m`: `-o max --zopfli`) | pngquant 3, then oxipng | OptiPNG, PNGCrush, AdvPNG, Zopfli, PNGOUT |
| JPEG | jpegtran (libjpeg-turbo): progressive and baseline, keeps the smaller | cjpegli if present, else jpegoptim `--max` | MozJPEG jpegtran, jpegoptim, Guetzli |
| GIF | gifsicle 1.98 `-O3` | gifsicle `--lossy` | giflossy 1.88 |
| SVG | svgo `--multipass` (via npm) | same | svgo 3.5, svgcleaner |
| AVIF / WebP / JPEG XL | avifenc, cwebp / gif2webp, cjxl | same, at `-q` | not supported |

**Options**

| Option | What it does |
| --- | --- |
| `-l`, `-q N` | Allow lossy compression; quality 0–100, default 80 |
| `-m` | Slowest, strongest settings |
| `-k` | Keep metadata. The default strips EXIF/XMP/comments but keeps colour profiles |
| `-b LIST` | Also try avif, webp, jxl (or `all`) and keep the smallest file |
| `-x LIST` | Leave formats out of `-b` (same as `-b all,-jxl`) |
| `--replace` | With `-b`: move the original to the Trash when another format wins |
| `-a LIST` | Always write extra copies in these formats |
| `-s PCT` | Leave a file untouched unless it shrinks by at least PCT % |
| `-n` | Dry run: only report savings |
| `-j N` | Parallel jobs, default = CPU count |
| `--install` | Install or upgrade all tools via MacPorts, svgo via npm, then check them |
| `-h` | Help with examples. Running the script with no arguments shows a suggested workflow |

The script lives in this session's outputs as `imgopt.sh`. A copy of the previous version is in the session scratchpad as `imgopt.prev.sh`.

## Design decisions

| Decision | Why |
| --- | --- |
| MacPorts, not Homebrew | The user's choice. Tools stay current through `port upgrade`. |
| No MozJPEG | The MacPorts package is an old 3.3.1 and can't be installed alongside libjpeg-turbo, which libjxl needs. |
| jpegli is optional | It was moved out of libjxl in 0.12.0 (July 2026) into google/jpegli, and MacPorts has no package for it. Without `cjpegli`, lossy JPEG falls back to jpegoptim. |
| Lossless by default | Matches ImageOptim. `-l` is needed for anything lossy, including lossy format conversion. |
| Keep a result only if smaller | Every candidate is compared, and the original is replaced only by a smaller, non-empty result. |
| Strip metadata but keep colour profiles | Matches ImageOptim's privacy behaviour without shifting colours. Downside: the EXIF rotation tag goes too, so use `-k` for camera photos. |
| Converted files go next to the original | Never overwrites an existing file. `--replace` moves originals to the Trash, so they can be recovered. |
| In-place overwrite with `cat`, Ctrl-C ignored meanwhile | Keeps permissions, extended attributes and hard links, and the file is never left half-written. |
| Stay in bash | The script mostly runs other programs. Python only becomes worth it for a quality search that compares formats at equal visual quality (see Next steps). |

## How it works

&#91;embedded content: imgopt.sh flow · main process, then per-file workers\]

The main process parses options, finds images and starts parallel workers by re-running the script with a hidden `--_worker` flag. Settings reach the workers as exported environment variables; a new option must be added to the `export` line in main.

A worker never writes a user's file unless the result is smaller and passes the `-s` threshold. Converted files are written under a temporary name and renamed only when complete. Each worker prints one tab-separated `RESULT` line per file, which `awk` turns into the progress lines and the final summary.

## Testing and what still needs verifying

All testing so far ran in a Linux sandbox with stand-in tools that only shrink files and log the commands they're called with. The script has not yet run on a Mac with the real tools.

Verified with stand-ins:

- Lossless, `-l`, `-b all`, `-x`, `--replace` (to the Trash), `-s` thresholds, `-n`, `-a`, and `--install` with mocked `port`, `sudo` and `npm`.
- File names with double spaces, a leading `-`, uppercase extensions and empty files.
- Error messages for missing or out-of-range option values and unknown formats.
- Skipping `.git` and `node_modules` folders, and no temporary folders left after Ctrl-C.

Still to check on a real Mac, starting with `-n` on a few sample files:

- [ ] `--install` with MacPorts: package names install, and every tool shows as ok.
- [ ] The installed versions accept these flags: `jpegtran -copy icc`, `jpegoptim --strip-exif` and related, `cwebp -metadata icc`, `oxipng --strip safe --alpha --zopfli`, `avifenc --ignore-exif`, `cjxl --lossless_jpeg`. A rejected flag makes that step silently do nothing.
- [ ] `gif2webp` is included in the MacPorts webp package.
- [ ] Output images open correctly, keep their colours, and animated GIFs still loop.
- [ ] `--replace` puts originals in the Trash (uses `/usr/bin/trash` on macOS 15+, otherwise `~/.Trash`).

## Known limitations and next steps

Known limitations:

- **Lossy `-b` doesn't compare at equal quality.** `-q 80` means something slightly different to each encoder, and AVIF tends to win while looking a bit softer.
- **Rotated JPEGs keep all their metadata** (including GPS), since stripping it would lose the rotation tag. PNG `eXIf` rotation isn't checked.
- **No jpegli out of the box.** Lossy JPEG uses jpegoptim unless the user builds `cjpegli` from google/jpegli.
- **No fallback when the winning format's file name is taken.** If `photo.avif` already exists, the script warns and keeps only the in-place result instead of trying the next-best format.
- **The savings summary counts converted copies as savings.** Without `--replace` it adds a line saying how many originals (and bytes) are still kept.
- **svgcleaner and Guetzli were dropped.** svgo alone handles SVG; jpegli supersedes Guetzli.

Possible next steps, roughly by value:

1. Run the Mac checklist above and fix any flags the real tools reject.
2. Add an optional jpegli build to `--install` (clone google/jpegli, build with cmake, copy `cjpegli` into PATH).
3. Compare formats at equal quality: search each encoder's quality setting until a perceptual score matches (ssimulacra2 or butteraugli). This is the point where a Python rewrite pays off.
4. Keep only the rotation tag when stripping (exiftool), instead of keeping all metadata of rotated JPEGs.
5. Add a Finder Quick Action or Shortcuts wrapper for drag-and-drop.
