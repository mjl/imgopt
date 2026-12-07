# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""--install-tools: install or upgrade the tools with the package manager
found (MacPorts, else Homebrew); without either, list what to install by hand.
--check-tools: show which tools are installed, where, and their versions."""

import importlib.metadata
import re
import subprocess
from collections.abc import Callable
from typing import Literal, NamedTuple

from imgopt.report import warn
from imgopt.tools import which

Manager = Literal["macports", "brew", "manual"]


class PackageManager(NamedTuple):
    label: str
    binary: str | None              # found on the search path: use it; None: always
    install: Callable[[], bool]     # False if installing failed


class Tool(NamedTuple):
    binary: str
    purpose: str
    port: str | None   # MacPorts port; None: not from a port (svgo comes via npm)
    formula: str       # Homebrew formula
    url: str           # upstream, for manual installs
    version_flag: str = "--version"
    stand_in: str | None = None   # optional tool: what's used without it


TOOLS = [
    Tool("oxipng", "PNG", "oxipng", "oxipng", "https://github.com/shssoichiro/oxipng"),
    Tool("pngquant", "PNG-lossy", "pngquant", "pngquant", "https://pngquant.org"),
    Tool("jpegtran", "JPEG", "libjpeg-turbo", "jpeg-turbo", "https://libjpeg-turbo.org", "-version"),
    Tool("jpegoptim", "JPEG-lossy-fallback", "jpegoptim", "jpegoptim", "https://github.com/tjko/jpegoptim"),
    # Homebrew's jpeg-xl doesn't build cjpegli; it's optional (jpegoptim stands in)
    Tool("cjpegli", "JPEG-lossy", "libjxl", "jpeg-xl", "https://github.com/google/jpegli",
         stand_in="jpegoptim"),
    Tool("gifsicle", "GIF", "gifsicle", "gifsicle", "https://www.lcdf.org/gifsicle/"),
    Tool("svgo", "SVG", None, "svgo", "https://github.com/svg/svgo (npm install -g svgo)"),
    Tool("avifenc", "AVIF", "libavif", "libavif", "https://github.com/AOMediaCodec/libavif"),
    Tool("cwebp", "WebP", "webp", "webp", "https://developers.google.com/speed/webp", "-version"),
    Tool("gif2webp", "GIF-to-WebP", "webp", "webp", "https://developers.google.com/speed/webp", "-version"),
    Tool("cjxl", "JPEG-XL", "libjxl", "jpeg-xl", "https://github.com/libjxl/libjxl"),
    # decodes JPEG XL for -Q's scoring; comes with cjxl
    Tool("djxl", "JPEG-XL-decode", "libjxl", "jpeg-xl", "https://github.com/libjxl/libjxl"),
]


def detect() -> Manager:
    """The first package manager in MANAGERS that's installed."""
    return next(key for key, m in MANAGERS.items() if m.binary is None or which(m.binary))


def install() -> bool:
    """Install with the detected package manager, then check the tools.
    False if installing failed (or couldn't start)."""
    manager = MANAGERS[detect()]
    print(f"==> package manager: {manager.label}", flush=True)
    ok = manager.install()
    if manager.binary:   # may have installed something (manual only lists)
        which.cache_clear()
        if ok:
            print()
            check()
    return ok


def _unique(names: list[str | None]) -> list[str]:
    return list(dict.fromkeys(n for n in names if n))


def _macports() -> bool:
    port = which("port")
    assert port
    installed = subprocess.run([port, "-q", "installed", "mozjpeg"], capture_output=True, text=True).stdout
    if "active" in installed:
        warn("mozjpeg is installed and conflicts with libjpeg-turbo (needed by libjxl).")
        warn("Remove it with: sudo port uninstall mozjpeg   then re-run --install.")
        return False

    # npm: use whatever npm is already there; otherwise the newest npmNN port
    ports = _unique([t.port for t in TOOLS])
    if npm := which("npm"):
        print(f"==> npm already installed ({npm}), not installing an npm port")
    elif npm_port := _newest_npm_port(port):
        ports.append(npm_port)

    print(f"==> sudo port -N install {' '.join(ports)}", flush=True)
    if subprocess.run(["sudo", port, "-N", "install", *ports]).returncode != 0:
        warn("port install failed")
        return False
    print("==> upgrading outdated ports among them (if any)", flush=True)
    subprocess.run(["sudo", port, "-N", "upgrade", *ports], stderr=subprocess.DEVNULL)
    which.cache_clear()

    print("==> sudo npm install -g svgo", flush=True)
    if npm := which("npm"):
        if subprocess.run(["sudo", npm, "install", "-g", "svgo"]).returncode != 0:
            warn("svgo install failed (SVG will be skipped)")
    else:
        warn("npm not found after install; SVG will be skipped")
    return True


def _brew() -> bool:
    brew = which("brew")
    assert brew
    formulae = _unique([t.formula for t in TOOLS])
    # no sudo: Homebrew refuses to run as root. `brew install` also upgrades
    # formulae that are already installed but outdated.
    print(f"==> brew install {' '.join(formulae)}", flush=True)
    if subprocess.run([brew, "install", *formulae]).returncode != 0:
        warn("brew install failed")
        return False
    return True


def _manual() -> bool:
    missing = [t for t in TOOLS if which(t.binary) is None]
    if not missing:
        print("No MacPorts or Homebrew found, but all tools are installed.")
        return True
    print("No MacPorts (https://www.macports.org) or Homebrew (https://brew.sh) found.")
    print("Install these tools by hand and put them on PATH:\n")
    for t in missing:
        print(f"  {t.binary:<10} {t.purpose:<20} {t.url}")
    print("\nMissing tools' formats/options will be skipped.")
    return True


# In detection order. MacPorts first: it's what imgopt was built around, and
# if both are there, tools.EXTRA_PATH finds the MacPorts binaries first anyway.
# manual matches always, so it must come last.
MANAGERS: dict[Manager, PackageManager] = {
    "macports": PackageManager("MacPorts", "port", _macports),
    "brew": PackageManager("Homebrew", "brew", _brew),
    "manual": PackageManager("manual", None, _manual),
}


def check() -> bool:
    """Print each tool's status, version and path. False if a tool that
    nothing stands in for is missing."""
    print("==> tool check")
    rows = []
    missing = False
    for t in TOOLS:
        exe = which(t.binary)
        if exe:
            rows.append(("ok", t.binary, t.purpose, _version(exe, t.version_flag), exe))
        elif t.stand_in:
            rows.append(("missing", t.binary, t.purpose, "", f"(optional, {t.stand_in} used instead)"))
        else:
            missing = True
            rows.append(("MISSING", t.binary, t.purpose, "", ""))
    rows.append(("ok", "mozjpeg", "JPEG", _module_version("mozjpeg-lossless-optimization"), "(Python module)"))
    for status, *cols in rows:
        print(f"  {status:<8} {cols[0]:<10} {cols[1]:<20} {cols[2]:<10} {cols[3]}".rstrip())
    if missing:
        warn("some tools missing; matching formats/options will be skipped (run: imgopt --install-tools)")
    return not missing


VERSION = re.compile(r"\d+(?:\.\d+)+")


def _version(exe: str, flag: str) -> str:
    # all print a version as the first dotted number, some to stderr
    try:
        proc = subprocess.run([exe, flag], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "?"
    m = VERSION.search(proc.stdout + proc.stderr)
    return m.group(0) if m else "?"


def _module_version(dist: str) -> str:
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return "?"


def _newest_npm_port(port: str) -> str | None:
    out = subprocess.run([port, "-q", "list", "npm[0-9]*"], capture_output=True, text=True).stdout
    names = {m.group(0) for m in re.finditer(r"^npm\d+\b", out, re.MULTILINE)}
    return max(names, key=lambda n: int(n[3:]), default=None)
