"""Command line: options, validation, running the jobs."""

import argparse
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from imgopt.config import DEFAULTS, Config, ConfigError, default_path, load, resolve, tilde
from imgopt.files import find_images
from imgopt.install import install
from imgopt.options import UsageError, int_range, parse_also, parse_best, percent
from imgopt.pipeline import process
from imgopt.report import Result, Summary, warn
from imgopt.settings import Settings
from imgopt.tools import have

ME = "imgopt"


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
  -x, --exclude LIST    leave formats out of --best (or: -b all,-jxl);
                        "-b none" turns --best off
      --replace         with --best: move the original to the Trash
  -a, --also LIST       always write extra copies in these formats
                        ("none" for no copies)

{b}Control{r}
  -s, --min-saving PCT  leave files alone unless they shrink by >= PCT%
  -d, --keep-dates      keep modification dates (converted copies get the
                        original's)
  -n, --dry-run         only report what would be saved
  -j, --jobs N          parallel jobs (default: CPU count)
      --install         install/upgrade all tools via MacPorts
  -h, --help            this help

{b}Configuration{r}
  -p, --preset NAME     use a named preset from the config file
  -c, --config FILE     config file (default: {tilde(default_path())})
      --show-config     show the settings in force and where they come from

The config file (TOML) sets defaults for the options above by their long
names, e.g. quality = 70; presets in [preset.NAME] tables override them, and
the command line overrides both. Yes/no options have a --no- form to turn
off what a config sets, e.g. --no-lossy.

{b}Examples{r}
  {ME} ~/Sites/img                   lossless, whole folder
  {ME} -n -l .                       preview lossy savings
  {ME} -l -q 75 -s 5 shots/          lossy, skip files saving < 5%
  {ME} -b all,-jxl photos/           lossless conversion, no JPEG XL
  {ME} -l -b all --replace photos/   smallest format wins, originals to Trash

Without -l, --best converts only losslessly (e.g. JPEG -> JXL, ~20% smaller).
With -l, quality scales differ per encoder; check results before --replace.
Short flags can be bundled (-nl), values given as --opt=value. Exit status
is 1 if a file couldn't be written or a path doesn't exist, 2 on usage or
config errors."""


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


def build_parser() -> Parser:
    """Options that a config file can set default to SUPPRESS, so that only
    those given on the command line show up (see _given)."""
    p = Parser(prog=ME, add_help=False, allow_abbrev=False, argument_default=argparse.SUPPRESS)
    flag = argparse.BooleanOptionalAction   # --lossy / --no-lossy
    p.add_argument("-l", "--lossy", action=flag)
    p.add_argument("-q", "--quality", type=int_range("quality", 0, 100))
    p.add_argument("-m", "--max", action=flag)
    p.add_argument("-k", "--keep-meta", action=flag)
    p.add_argument("-b", "--best", action="append")
    p.add_argument("-x", "--exclude", action="append")
    p.add_argument("--replace", action=flag)
    p.add_argument("-a", "--also", action="append")
    p.add_argument("-s", "--min-saving", type=percent)
    p.add_argument("-d", "--keep-dates", action=flag)
    p.add_argument("-j", "--jobs", type=int_range("jobs", 1, None))
    p.add_argument("-n", "--dry-run", action="store_true", default=False)
    p.add_argument("-p", "--preset", default=None)
    p.add_argument("-c", "--config", type=Path, default=None)
    p.add_argument("--show-config", action="store_true", default=False)
    p.add_argument("--install", action="store_true", default=False)
    p.add_argument("-h", "--help", action="store_true", default=False)
    p.add_argument("paths", nargs="*", default=[])
    return p


def _given(args: argparse.Namespace) -> dict[str, object]:
    """The config-file options given on the command line, by config key."""
    given = {k.replace("_", "-"): v for k, v in vars(args).items()}
    return {k: v for k, v in given.items() if k in DEFAULTS}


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
    try:
        cfg = load(args.config)
        values, sources = resolve(cfg, args.preset, _given(args))
        settings = Settings(
            lossy=values["lossy"], quality=values["quality"], max_effort=values["max"],
            keep_meta=values["keep-meta"], best=parse_best(values["best"], values["exclude"]),
            also=parse_also(values["also"]), replace=values["replace"], min_saving=values["min-saving"],
            dry_run=args.dry_run, keep_dates=values["keep-dates"],
        )
        if settings.replace and not settings.best:
            raise UsageError("--replace needs --best")
    except (ConfigError, UsageError) as e:
        warn(str(e))
        return 2
    jobs = values["jobs"] or os.process_cpu_count() or 4
    if args.show_config:
        print(show_config(cfg, args.preset, settings, jobs, sources))
        return 0
    if not args.paths:
        print(usage())
        return 2
    for tool, kind in (("oxipng", "PNG"), ("gifsicle", "GIF"), ("svgo", "SVG")):
        if not have(tool):
            warn(f"{tool} not found, {kind} files will be skipped (run: {ME} --install)")
    return run(args.paths, settings, jobs)


def show_config(cfg: Config, preset: str | None, s: Settings, jobs: int, sources: dict[str, str]) -> str:
    """The settings in force as config-file TOML, each commented with where
    it came from unless that is the built-in default."""
    order = ["default", "config", f"preset {preset}", "command line"]
    rows = [
        ("lossy", s.lossy, sources["lossy"]),
        ("quality", s.quality, sources["quality"]),
        ("max", s.max_effort, sources["max"]),
        ("keep-meta", s.keep_meta, sources["keep-meta"]),
        ("best", list(s.best), max(sources["best"], sources["exclude"], key=order.index)),
        ("also", list(s.also), sources["also"]),
        ("replace", s.replace, sources["replace"]),
        ("min-saving", s.min_saving, sources["min-saving"]),
        ("keep-dates", s.keep_dates, sources["keep-dates"]),
        ("jobs", jobs, sources["jobs"]),
    ]
    lines = [f"# config file: {tilde(cfg.path)}" + ("" if cfg.found else " (not found)")]
    if cfg.presets:
        lines.append(f"# presets: {', '.join(cfg.presets)}")
    if preset:
        lines.append(f"# using preset: {preset}")
    lines.append("")
    entries = [(f"{key} = {_toml(value)}", source) for key, value, source in rows]
    width = max(len(e) for e, _ in entries)
    for entry, source in entries:
        if source == "default" and entry.startswith("jobs"):
            source = "CPU count"
        lines.append(entry if source == "default" else f"{entry:{width}}  # {source}")
    return "\n".join(lines)


def _toml(value: object) -> str:
    match value:
        case bool():
            return "true" if value else "false"
        case float():
            return f"{value:g}"
        case list():
            return "[" + ", ".join(f'"{v}"' for v in value) + "]"
    return str(value)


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
