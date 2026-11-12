"""Finding and running the external image tools."""

import functools
import os
import shutil
import subprocess
from pathlib import Path

# MacPorts' directories, searched before PATH
EXTRA_PATH: tuple[str, ...] = ("/opt/local/bin", "/opt/local/sbin")


def search_path() -> str:
    return os.pathsep.join([*EXTRA_PATH, os.environ.get("PATH", "")])


@functools.cache
def which(name: str) -> str | None:
    return shutil.which(name, path=search_path())


def have(name: str) -> bool:
    return which(name) is not None


def run(name: str, *args: str | int | Path, stdout: Path | None = None) -> bool:
    """Run tool NAME quietly (output to STDOUT if given). True if it exists and
    exited 0."""
    exe = which(name)
    if exe is None:
        return False
    cmd = [exe, *map(_arg, args)]
    env = {**os.environ, "PATH": search_path()}   # e.g. svgo needs node
    try:
        if stdout is None:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, env=env)
        else:
            with open(stdout, "wb") as out:
                proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=out,
                                      stderr=subprocess.DEVNULL, env=env)
    except OSError:
        return False
    return proc.returncode == 0


def _arg(a: str | int | Path) -> str:
    # a path like "-foo.png" would be read as an option
    if isinstance(a, Path) and str(a).startswith("-"):
        return f"./{a}"
    return str(a)
