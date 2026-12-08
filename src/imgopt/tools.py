# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Finding and running the external image tools."""

import functools
import os
import shutil
import signal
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
    out = (str(stdout), os.O_WRONLY | os.O_CREAT | os.O_TRUNC) if stdout else (os.devnull, os.O_WRONLY)
    # posix_spawn, not fork + exec (subprocess): tools run from worker threads
    # while others work, and fork runs other libraries' fork handlers, which
    # can deadlock with another thread (OpenBLAS' did, scoring for -Q). The
    # child opens its stdin/stdout/stderr itself; SIGPIPE and SIGXFSZ, which
    # Python ignores and a child would inherit, go back to their defaults as
    # subprocess does.
    actions = [(os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
               (os.POSIX_SPAWN_OPEN, 1, *out, 0o666),
               (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0)]
    try:
        pid = os.posix_spawn(exe, cmd, env, file_actions=actions, setsigdef=(signal.SIGPIPE, signal.SIGXFSZ))
    except OSError:
        return False
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0


def _arg(a: Arg) -> str:
    # a path like "-foo.png" would be read as an option
    if isinstance(a, Path) and str(a).startswith("-"):
        return f"./{a}"
    return str(a)
