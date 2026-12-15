# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""--make-app: a macOS app that opens the imgopt window (window.py). The app is
only a launcher: its executable is a shell script running this imgopt
installation's Python, so it needs that installation and the tools."""

import os
import plistlib
import shlex
import sys
from pathlib import Path

from imgopt import __version__
from imgopt.files import new_app_path
from imgopt.gui import icon

LOG = Path("~/Library/Logs/imgopt-app.log").expanduser()
BUNDLE_ID = "at.laubach.imgopt"
PYTHON = "python"   # the link to framework_python() in the app's Contents/MacOS


def framework_python() -> Path | None:
    """The executable of a framework build's Python.app, if this Python is
    one (python.org, MacPorts, Homebrew); None otherwise.

    A framework build's bin/python3.x is a stub that re-execs this
    executable, so the process's bundle, and with it its bundle identifier
    (org.python.python), Dock name and privacy permissions, is Python.app's.
    A symlink to it inside the app's Contents/MacOS makes the app the
    process's bundle instead: macOS goes by the path executed, not the one
    it resolves to. A symlink, not a copy, so updates of this Python apply
    (the executable is only a trampoline into the framework's library). A
    wrapper that execs python can't do it: exec leaves the bundle.
    __PYVENV_LAUNCHER__ tells it which python it stands for (a venv's, say),
    as the stub does."""
    exe = Path(sys.base_prefix) / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    return exe if exe.is_file() else None


def script(log: Path = LOG, bundled: bool = False) -> str:
    """The app's executable. Output goes to LOG: an app has no terminal,
    and Python tracebacks would be lost. BUNDLED: run the link to
    framework_python() next to the script, standing for this Python."""
    lines = ["#!/bin/sh"]
    # Apps started from Finder don't get the shell's environment: fall back
    # to the XDG_CONFIG_HOME in force now, so the app reads the same config
    # file as the command line. One set when the app starts (launchctl
    # setenv, a future macOS) wins. An if, not ${VAR:-...}: quoting inside
    # that differs between shells.
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    if os.path.isabs(xdg):   # config.default_path ignores relative ones
        lines.append(f'if [ -z "$XDG_CONFIG_HOME" ]; then export XDG_CONFIG_HOME={shlex.quote(xdg)}; fi')
    if bundled:
        lines.append(f"export __PYVENV_LAUNCHER__={shlex.quote(sys.executable)}")
        python = f'"$(dirname "$0")"/{PYTHON}'
    else:
        python = shlex.quote(sys.executable)
    lines.append(f'exec {python} -m imgopt.gui "$@" >> {shlex.quote(str(log))} 2>&1')
    return "\n".join(lines) + "\n"


def info(name: str) -> dict:
    return {
        "CFBundleName": name,
        "CFBundleDisplayName": name,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": "imgopt",
        "CFBundleIconFile": "imgopt.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": __version__.rsplit(".", 1)[0],
        "CFBundleVersion": __version__,
        "CFBundleInfoDictionaryVersion": "6.0",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
        # so images and folders can be dropped on the Dock icon; Alternate:
        # never the default app for opening them
        "CFBundleDocumentTypes": [{
            "CFBundleTypeName": "Image or folder",
            "CFBundleTypeRole": "Editor",
            "LSHandlerRank": "Alternate",
            "LSItemContentTypes": ["public.png", "public.jpeg", "com.compuserve.gif", "public.svg-image",
                                   "public.folder"],
        }],
    }


def make(app: Path) -> Path:
    """Create the app APP (.app is added if missing); returns its path.
    Raises OSError if it exists or can't be created."""
    app = new_app_path(app)
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info(app.stem), f)
    python = framework_python()
    if python is not None:
        (macos / PYTHON).symlink_to(python)
    exe = macos / "imgopt"
    exe.write_text(script(bundled=python is not None))
    exe.chmod(0o755)
    resources = app / "Contents" / "Resources"
    resources.mkdir()
    icon.write_icns(resources / "imgopt.icns")
    return app
