"""--make-app: a macOS app that opens the imgopt window (window.py). The app is
only a launcher: its executable is a shell script running this imgopt
installation's Python, so it needs that installation and the tools."""

import os
import plistlib
import shlex
import sys
from pathlib import Path

from imgopt import __version__
from imgopt.gui import icon

LOG = Path("~/Library/Logs/imgopt-app.log").expanduser()


def script(log: Path = LOG) -> str:
    """The app's executable. Output goes to LOG: an app has no terminal,
    and Python tracebacks would be lost."""
    python = shlex.quote(sys.executable)
    lines = ["#!/bin/sh"]
    # Apps started from Finder don't get the shell's environment: fall back
    # to the XDG_CONFIG_HOME in force now, so the app reads the same config
    # file as the command line. One set when the app starts (launchctl
    # setenv, a future macOS) wins. An if, not ${VAR:-...}: quoting inside
    # that differs between shells.
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    if os.path.isabs(xdg):   # config.default_path ignores relative ones
        lines.append(f'if [ -z "$XDG_CONFIG_HOME" ]; then export XDG_CONFIG_HOME={shlex.quote(xdg)}; fi')
    lines.append(f'exec {python} -m imgopt.gui "$@" >> {shlex.quote(str(log))} 2>&1')
    return "\n".join(lines) + "\n"


def info(name: str) -> dict:
    return {
        "CFBundleName": name,
        "CFBundleDisplayName": name,
        "CFBundleIdentifier": f"local.imgopt.{''.join(c for c in name if c.isalnum()) or 'app'}",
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
    if app.suffix != ".app":
        app = app.with_name(app.name + ".app")
    if os.path.lexists(app):
        raise FileExistsError(f"{app} exists, not overwriting")
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info(app.stem), f)
    exe = macos / "imgopt"
    exe.write_text(script())
    exe.chmod(0o755)
    resources = app / "Contents" / "Resources"
    resources.mkdir()
    icon.write_icns(resources / "imgopt.icns")
    return app
