# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Command line: options, validation, running the jobs."""

import argparse
import contextlib
import logging
import os
import signal
import sys
from pathlib import Path
from typing import Any

from imgopt import __version__, droplet
from imgopt.config import DEFAULTS, ConfigError, default_path, load, resolve
from imgopt.files import find_images
from imgopt.gui import launcher
from imgopt.install import check, install
from imgopt.options import UsageError, int_range, perception_quality, percent
from imgopt.perceptual import problem
from imgopt.pipeline import process_all
from imgopt.report import Status, Summary, log, tilde, warn
from imgopt.settings import Settings
from imgopt.tools import have, warn_missing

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
  -Q, --perception-quality N
                        instead of -q, the lowest quality whose result
                        reaches SSIMULACRA2 score N (30-95) against the
                        source: 90 visually lossless, 80 high, 70 medium,
                        50 low; implies -l. "off" or --no-perception-quality
                        turns off what a config sets
  -m, --max             slowest/strongest settings
  -k, --keep-meta       keep EXIF etc. (default strips it but keeps colour
                        profiles and the rotation of JPEGs)

{b}Format conversion{r}
  -b, --best LIST       also try avif,webp,jxl,png,jpg,gif (or "all"), keep
                        the smallest; it is written next to the original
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
  -j, --jobs N          parallel jobs (default: CPU count, half with -m)
      --install-tools   install/upgrade all tools via MacPorts or Homebrew
                        (whichever is found); without either, list them
      --check-tools     show which tools are installed, versions and paths
  -V, --version         show the version
  -h, --help            this help

{b}Configuration{r}
  -p, --preset NAME     use a named preset from the config file
  -c, --config FILE     config file (default: {tilde(default_path())})
      --show-config     show the settings in force and where they come from
      --make-droplet APP
                        create a macOS app that optimizes images and folders
                        dropped on it, with -p and -c as given here
      --make-app APP    create a macOS app with a window to drop images and
                        folders on, showing each file's result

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
  {ME} -n -Q 80 -b all photos/       smallest format at equal visual quality

Without -l, --best converts only losslessly (e.g. JPEG -> JXL, ~20% smaller).
To JPEG only with -l; to GIF losslessly only if <= 256 colours. With -m,
--best also encodes a JPEG's pixels losslessly as AVIF and WebP (can win for
screenshots and graphics saved as JPEG).
With -l, quality scales differ per encoder; check results before --replace,
or use -Q to compare formats at the same visual quality (slower: several
encodes per format).
Short flags can be bundled (-nl), values given as --opt=value. Exit status
is 1 if a file couldn't be written or a path doesn't exist, 2 on usage or
config errors."""


def suggest() -> str:
    """Shown when run without arguments."""
    lines = ["imgopt — ImageOptim-style image optimizer. Suggested usage:", ""]
    if not all(have(t) for t in ("oxipng", "jpegtran", "gifsicle", "svgo")):
        lines += ["  0. Install the tools first (MacPorts or Homebrew):", f"       {ME} --install-tools", ""]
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
    p.add_argument("-Q", "--perception-quality", type=perception_quality)
    p.add_argument("--no-perception-quality", dest="perception_quality", action="store_const", const=None)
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
    p.add_argument("--make-droplet", type=Path, default=None, metavar="APP")
    p.add_argument("--make-app", type=Path, default=None, metavar="APP")
    p.add_argument("--install-tools", action="store_true", default=False)
    p.add_argument("--check-tools", action="store_true", default=False)
    p.add_argument("-V", "--version", action="store_true", default=False)
    p.add_argument("-h", "--help", action="store_true", default=False)
    p.add_argument("paths", nargs="*", default=[])
    return p


def _given(args: argparse.Namespace) -> dict[str, Any]:
    """The config-file options given on the command line, by config key."""
    given = {k.replace("_", "-"): v for k, v in vars(args).items()}
    return {k: v for k, v in given.items() if k in DEFAULTS}


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    _log_to_stderr()
    for sig in (signal.SIGTERM, signal.SIGHUP):   # stop cleanly, like Ctrl-C
        signal.signal(sig, _interrupt)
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
    if args.version:
        print(f"{ME} {__version__}")
        return 0
    if args.make_droplet:
        return _make_droplet(args)
    if args.make_app:
        return _make_app(args)
    if args.install_tools:
        if not install():
            return 1
        if not args.paths:
            return 0
        print()
    elif args.check_tools:   # --install-tools already ends with the check
        ok = check()
        if not args.paths:
            return 0 if ok else 1
        print()
    try:
        options = resolve(load(args.config), args.preset, _given(args))
        settings = options.settings(args.dry_run)
    except (ConfigError, UsageError) as e:
        warn(str(e))
        return 2
    if args.show_config:
        print(options.show())
        return 0
    if not args.paths:
        print(usage())
        return 2
    if why := problem(settings):
        warn(why)
        return 2
    warn_missing()
    return run(args.paths, settings, options.jobs())


def _make_droplet(args: argparse.Namespace) -> int:
    if _given(args) or args.dry_run or args.paths or args.install_tools or args.check_tools or args.show_config:
        warn("--make-droplet only takes -p and -c; put other options in a preset")
        return 2
    try:
        resolve(load(args.config), args.preset, {}).settings()   # check the preset now, not on each drop
    except (ConfigError, UsageError) as e:
        warn(str(e))
        return 2
    try:
        app = droplet.make(args.make_droplet, args.preset, args.config)
    except OSError as e:
        warn(str(e))
        return 1
    print(f"created {app}: drop images or folders on it (log: {tilde(droplet.LOG)})")
    return 0


def _make_app(args: argparse.Namespace) -> int:
    if (_given(args) or args.dry_run or args.paths or args.install_tools or args.check_tools or args.show_config
            or args.preset or args.config or args.make_droplet):
        warn("--make-app takes no other options; presets are chosen in its window")
        return 2
    try:
        app = launcher.make(args.make_app)
    except OSError as e:
        warn(str(e))
        return 1
    print(f"created {app}: open it, then drop images or folders on its window (log: {tilde(launcher.LOG)})")
    return 0


def run(paths: list[str], settings: Settings, jobs: int) -> int:
    files, ok = find_images(paths)
    status = Status(sys.stderr if sys.stderr.isatty() else None)
    summary = Summary(settings.dry_run, len(files), progress=sys.stdout.isatty(), status=status)
    _Stderr.status = status
    try:
        with contextlib.closing(process_all(files, settings, jobs, status.update)) as results:
            for _, result in results:
                summary.complete(result)
                if result:
                    ok &= result.ok
    except KeyboardInterrupt:
        return 130
    finally:
        status.close()
        _Stderr.status = Status(None)
    summary.finish()
    return 0 if ok else 1


class _Stderr(logging.Handler):
    """Warnings as "imgopt: message" on the current sys.stderr."""

    status = Status(None)   # the status line to clear first, while running

    def emit(self, record: logging.LogRecord) -> None:
        with self.status.suspended():
            print(f"{ME}: {record.getMessage()}", file=sys.stderr, flush=True)


def _log_to_stderr() -> None:
    if not any(isinstance(h, _Stderr) for h in log.handlers):
        log.addHandler(_Stderr())
