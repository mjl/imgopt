"""Command line: options, validation, running the jobs."""

import argparse
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from imgopt.files import find_images
from imgopt.install import install
from imgopt.pipeline import process
from imgopt.report import Result, Summary, warn
from imgopt.settings import FORMATS, Settings
from imgopt.tools import have

ME = "imgopt"


class UsageError(Exception):
    pass


def usage() -> str:
    b, r = ("\033[1m", "\033[0m") if sys.stdout.isatty() else ("", "")
    return f"""\
{b}imgopt{r} — optimize PNG, JPEG, GIF and SVG in place (lossless by default).
A file is only replaced if the result is smaller. Symlinks are not followed;
.git, node_modules and Trash folders are skipped.

{b}Usage:{r} {ME} [options] FILE|DIR ...

{b}Compression{r}
  -l, --lossy           allow lossy compression
  -q, --quality N       quality for lossy encodes, 0-100 (default 80)
  -m, --max             slowest/strongest settings
  -k, --keep-meta       keep EXIF etc. (default strips it but keeps colour
                        profiles and the rotation of JPEGs)

{b}Format conversion{r}
  -b, --best LIST       also try avif,webp,jxl (or "all"), keep the smallest;
                        the winner is written next to the original
  -x, --exclude LIST    leave formats out of --best (or: -b all,-jxl)
      --replace         with --best: move the original to the Trash
  -a, --also LIST       always write extra copies in these formats

{b}Control{r}
  -s, --min-saving PCT  leave files alone unless they shrink by >= PCT%
  -d, --keep-dates      keep modification dates (converted copies get the
                        original's)
  -n, --dry-run         only report what would be saved
  -j, --jobs N          parallel jobs (default: CPU count)
      --install         install/upgrade all tools via MacPorts
  -h, --help            this help

{b}Examples{r}
  {ME} ~/Sites/img                   lossless, whole folder
  {ME} -n -l .                       preview lossy savings
  {ME} -l -q 75 -s 5 shots/          lossy, skip files saving < 5%
  {ME} -b all,-jxl photos/           lossless conversion, no JPEG XL
  {ME} -l -b all --replace photos/   smallest format wins, originals to Trash

Without -l, --best converts only losslessly (e.g. JPEG -> JXL, ~20% smaller).
With -l, quality scales differ per encoder; check results before --replace.
Short flags can be bundled (-nl), values given as --opt=value. Exit status
is 1 if a file couldn't be written or a path doesn't exist, 2 on usage errors."""


def suggest() -> str:
    """Shown when run without arguments."""
    lines = ["imgopt — ImageOptim-style image optimizer. Suggested usage:", ""]
    if not all(have(t) for t in ("oxipng", "jpegtran", "gifsicle", "svgo")):
        lines += ["  0. Install the tools first (MacPorts):", f"       {ME} --install", ""]
    lines += [
        "  1. Preview what lossless optimization would save:",
        f"       {ME} -n ~/Pictures/web",
        "  2. Optimize in place, only touching files that shrink by 3% or more:",
        f"       {ME} -s 3 ~/Pictures/web",
        "  3. For web images, also find the smallest modern format (AVIF/WebP/JXL):",
        f"       {ME} -n -l -b all ~/Pictures/web",
        "  4. Same, but leave out formats you don't want (here JPEG XL):",
        f"       {ME} -n -l -b all -x jxl ~/Pictures/web",
        "",
        f"  All options and more examples:  {ME} --help",
    ]
    return "\n".join(lines)


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        warn(message)
        print(f"Run '{ME} --help' for usage.", file=sys.stderr)
        sys.exit(2)


def _int_range(name: str, lo: int, hi: int | None):
    def parse(value: str) -> int:
        if not value.isdigit() or int(value) < lo or (hi is not None and int(value) > hi):
            raise argparse.ArgumentTypeError(f"{name} must be {lo}-{hi}" if hi is not None
                                             else f"{name} must be a positive number")
        return int(value)
    return parse


def _percent(value: str) -> float:
    if not re.fullmatch(r"\d+(\.\d*)?|\.\d+", value) or float(value) > 100:
        raise argparse.ArgumentTypeError("min-saving must be a percentage, 0-100")
    return float(value)


def build_parser() -> Parser:
    p = Parser(prog=ME, add_help=False, allow_abbrev=False)
    p.add_argument("-l", "--lossy", action="store_true")
    p.add_argument("-q", "--quality", type=_int_range("quality", 0, 100), default=80)
    p.add_argument("-m", "--max", action="store_true")
    p.add_argument("-k", "--keep-meta", action="store_true")
    p.add_argument("-b", "--best", action="append", default=[])
    p.add_argument("-x", "--exclude", action="append", default=[])
    p.add_argument("--replace", action="store_true")
    p.add_argument("-a", "--also", action="append", default=[])
    p.add_argument("-s", "--min-saving", type=_percent, default=0.0)
    p.add_argument("-d", "--keep-dates", action="store_true")
    p.add_argument("-n", "--dry-run", action="store_true")
    p.add_argument("-j", "--jobs", type=_int_range("jobs", 1, None))
    p.add_argument("--install", action="store_true")
    p.add_argument("-h", "--help", action="store_true")
    p.add_argument("paths", nargs="*")
    return p


def _tokens(lists: list[str]) -> list[str]:
    """Format names from comma-separated LISTS, lowercased, jpegxl -> jxl."""
    return [re.sub(r"jpeg-*xl", "jxl", t) for v in lists for t in v.lower().replace(",", " ").split()]


def parse_best(best: list[str], exclude: list[str]) -> tuple[str, ...]:
    """--best/--exclude: expand "all", drop "-fmt" entries and exclusions,
    dedupe. --exclude alone implies --best all."""
    if not best and not exclude:
        return ()
    include, excluded = [], set()
    for t in _tokens(best or ["all"]):
        if t == "all":
            include += FORMATS
        elif t in FORMATS:
            include.append(t)
        elif t.startswith("-") and t[1:] in FORMATS:
            excluded.add(t[1:])
        else:
            raise UsageError(f"unknown format '{t}' (use avif, webp, jxl, all)")
    for t in _tokens(exclude):
        if t not in FORMATS:
            raise UsageError(f"unknown format '{t}' (use avif, webp, jxl)")
        excluded.add(t)
    formats = tuple(dict.fromkeys(t for t in include if t not in excluded))
    if not formats:
        raise UsageError("--best: nothing left after exclusions")
    return formats


def parse_also(also: list[str]) -> tuple[str, ...]:
    for t in (tokens := _tokens(also)):
        if t not in FORMATS:
            raise UsageError(f"unknown --also format '{t}' (use avif, webp, jxl)")
    return tuple(dict.fromkeys(tokens))


def main(argv: list[str] | None = None) -> int:
    try:
        rc = _main(sys.argv[1:] if argv is None else argv)
        sys.stdout.flush()   # surface a closed pipe here, not at exit
        return rc
    except BrokenPipeError:   # e.g. piped into head: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1


def _main(argv: list[str]) -> int:
    if not argv:
        print(suggest())
        return 1
    args = build_parser().parse_args(argv)
    if args.help:
        print(usage())
        return 0
    if args.install:
        if not install():
            return 1
        if not args.paths:
            return 0
        print()
    if not args.paths:
        print(usage())
        return 2
    try:
        settings = Settings(
            lossy=args.lossy, quality=args.quality, max_effort=args.max, keep_meta=args.keep_meta,
            best=parse_best(args.best, args.exclude), also=parse_also(args.also),
            replace=args.replace, min_saving=args.min_saving, dry_run=args.dry_run,
            keep_dates=args.keep_dates,
        )
        if settings.replace and not settings.best:
            raise UsageError("--replace needs --best")
    except UsageError as e:
        warn(str(e))
        return 2
    for tool, kind in (("oxipng", "PNG"), ("gifsicle", "GIF"), ("svgo", "SVG")):
        if not have(tool):
            warn(f"{tool} not found, {kind} files will be skipped (run: {ME} --install)")
    return run(args.paths, settings, args.jobs or os.process_cpu_count() or 4)


def run(paths: list[str], settings: Settings, jobs: int) -> int:
    files, ok = find_images(paths)
    summary = Summary(settings.dry_run, len(files), progress=sys.stdout.isatty())
    cancel = threading.Event()
    pool = ThreadPoolExecutor(jobs)
    try:
        futures = [pool.submit(_process, name, settings, cancel) for name in files]
        for future in as_completed(futures):
            result = future.result()
            summary.complete(result)
            if result:
                ok &= result.ok
    except KeyboardInterrupt:
        # running jobs finish any write they started, then stop
        cancel.set()
        pool.shutdown(cancel_futures=True)
        return 130
    pool.shutdown()
    summary.finish()
    return 0 if ok else 1


def _process(name: str, settings: Settings, cancel: threading.Event) -> Result | None:
    try:
        return process(name, settings, cancel)
    except Exception as e:   # one bad file must not stop the run
        warn(f"{name}: {e!r}")
        return Result(name, 0, 0, ok=False)
