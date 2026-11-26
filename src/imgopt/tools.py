# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Finding and running the external image tools."""

import contextlib
import functools
import os
import shutil
import subprocess
from pathlib import Path
from typing import TypeAlias

from imgopt.report import warn

# MacPorts' then Homebrew's (Apple silicon, Intel) directories, searched
# before PATH: apps and droplets started from Finder don't get the shell's PATH
EXTRA_PATH: tuple[str, ...] = ("/opt/local/bin", "/opt/local/sbin", "/opt/homebrew/bin", "/usr/local/bin")

Arg: TypeAlias = str | int | Path   # a tool's command-line argument


def search_path() -> str:
    return os.pathsep.join([*EXTRA_PATH, os.environ.get("PATH", "")])


@functools.cache
def which(name: str) -> str | None:
    return shutil.which(name, path=search_path())


def have(name: str) -> bool:
    return which(name) is not None


def warn_missing() -> None:
    """Warn about missing tools that a whole format depends on."""
    for tool, kind in (("oxipng", "PNG"), ("gifsicle", "GIF"), ("svgo", "SVG")):
        if not have(tool):
            warn(f"{tool} not found, {kind} files will be skipped (run: imgopt --install-tools)")


def run(name: str, *args: Arg, stdout: Path | None = None) -> bool:
    """Run tool NAME quietly (output to STDOUT if given). True if it exists and
    exited 0."""
    exe = which(name)
    if exe is None:
        return False
    cmd = [exe, *map(_arg, args)]
    env = {**os.environ, "PATH": search_path()}   # e.g. svgo needs node
    try:
        with open(stdout, "wb") if stdout else contextlib.nullcontext(subprocess.DEVNULL) as out:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL, env=env)
    except OSError:
        return False
    return proc.returncode == 0


def _arg(a: Arg) -> str:
    # a path like "-foo.png" would be read as an option
    if isinstance(a, Path) and str(a).startswith("-"):
        return f"./{a}"
    return str(a)
