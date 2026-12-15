# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from imgopt import droplet
from imgopt.cli import main
from imgopt.gui import launcher

macos = pytest.mark.skipif(not os.path.exists("/usr/bin/osacompile"), reason="needs macOS")


def drop(tmp_path: Path, *paths: Path, preset: str | None = None, config: Path | None = None) -> list[str]:
    """Run the droplet's shell command on PATHS, as the AppleScript does."""
    prefix, suffix = droplet.command(preset, config, log=tmp_path / "drop.log")
    cmd = prefix + "".join(" " + shlex.quote(str(p)) for p in paths) + suffix
    return subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, check=True).stdout.splitlines()


def test_command_ok(tmp_path):
    (tmp_path / "empty").mkdir()
    assert drop(tmp_path, tmp_path / "empty") == ["ok", "no images found"]


def test_command_failed(tmp_path):
    assert drop(tmp_path, tmp_path / "it's missing") == ["failed", "no images found"]
    assert "it's missing: no such file or directory" in (tmp_path / "drop.log").read_text()


def test_command_uses_preset(tmp_path, config_home):
    (config_home / "imgopt" / "config.toml").write_text("[preset.web]\nlossy = true\n")
    (tmp_path / "empty").mkdir()
    assert drop(tmp_path, tmp_path / "empty", preset="web") == ["ok", "no images found"]
    assert drop(tmp_path, tmp_path / "empty", preset="nope")[0] == "failed"


def test_script_quoting():
    s = droplet.script('My "Web"', "web", Path('/a "b"/c.toml'))
    assert 'with title "My \\"Web\\""' in s
    assert "--preset web --config '/a \\\"b\\\"/c.toml' --" in s


@macos
def test_make(tmp_path, capsys):
    assert main(["--make-droplet", str(tmp_path / "Web")]) == 0
    app = tmp_path / "Web.app"
    assert (app / "Contents/Resources/Scripts/main.scpt").exists()
    assert "created" in capsys.readouterr().out
    source = subprocess.run(["/usr/bin/osadecompile", str(app)], capture_output=True, text=True).stdout
    assert "on open theItems" in source and "-m imgopt --" in source
    assert main(["--make-droplet", str(app)]) == 1
    assert "exists, not overwriting" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["-l"], ["x.png"], ["-p", "nope"], ["-n"]])
def test_make_errors(tmp_path, capsys, argv):
    assert main(["--make-droplet", str(tmp_path / "Web"), *argv]) == 2
    assert capsys.readouterr().err.startswith("imgopt: ")
    assert not (tmp_path / "Web.app").exists()


def test_make_app(tmp_path, capsys):
    assert main(["--make-app", str(tmp_path / "Optimizer")]) == 0
    app = tmp_path / "Optimizer.app"
    assert "created" in capsys.readouterr().out
    with open(app / "Contents/Info.plist", "rb") as f:
        info = plistlib.load(f)
    assert info["CFBundleName"] == "Optimizer" and info["CFBundleExecutable"] == "imgopt"
    assert info["CFBundleIdentifier"] == launcher.BUNDLE_ID
    assert "public.folder" in info["CFBundleDocumentTypes"][0]["LSItemContentTypes"]
    exe = app / "Contents/MacOS/imgopt"
    assert os.access(exe, os.X_OK)
    python = launcher.framework_python()
    if python is None:
        assert f"exec {shlex.quote(sys.executable)} -m imgopt.gui" in exe.read_text()
    else:
        assert (app / "Contents/MacOS/python").readlink() == python
    assert (app / "Contents/Resources/imgopt.icns").read_bytes()[:4] == b"icns"
    assert main(["--make-app", str(app)]) == 1
    assert "exists, not overwriting" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["-l"], ["x.png"], ["-p", "web"], ["-n"]])
def test_make_app_errors(tmp_path, capsys, argv):
    assert main(["--make-app", str(tmp_path / "Optimizer"), *argv]) == 2
    assert "--make-app takes no other options" in capsys.readouterr().err
    assert not (tmp_path / "Optimizer.app").exists()


@pytest.mark.skipif(launcher.framework_python() is None, reason="needs a framework build of Python")
def test_app_bundle(tmp_path, monkeypatch):
    """The app's process has the app's bundle, not Python.app's, and runs
    this Python (with its packages, a venv's say)."""
    monkeypatch.setattr(launcher.icon, "write_icns", lambda path: None)   # not needed here
    app = launcher.make(tmp_path / "Optimizer")
    exe = app / "Contents/MacOS/imgopt"
    probe = ("-c 'import sys; from Foundation import NSBundle; b = NSBundle.mainBundle(); "
             "print(b.bundleIdentifier(), b.bundlePath(), sys.prefix)'")
    exe.write_text(launcher.script(tmp_path / "app.log", bundled=True).replace("-m imgopt.gui", probe))
    subprocess.run([str(exe)], check=True)
    assert (tmp_path / "app.log").read_text().split() == [launcher.BUNDLE_ID, str(app), sys.prefix]


@pytest.mark.parametrize(("xdg", "at_start", "expected"), [
    ("/x/my config", None, "/x/my config"),
    ("/x/my config", "/set/at start", "/set/at start"),
    ("", None, None),
    ("relative", None, None),
])
def test_launcher_script(tmp_path, monkeypatch, xdg, at_start, expected):
    """The app's executable starts this Python with -m imgopt.gui, with the
    XDG_CONFIG_HOME in force when it was made (Finder doesn't pass it),
    unless one is set when it starts."""
    monkeypatch.setenv("XDG_CONFIG_HOME", xdg)
    probe = "-c 'import imgopt.gui, os, sys; print(sys.argv[1:], os.environ.get(\"XDG_CONFIG_HOME\"))'"
    script = launcher.script(tmp_path / "app.log").replace("-m imgopt.gui", probe)
    exe = tmp_path / "run"
    exe.write_text(script)
    exe.chmod(0o755)
    monkeypatch.delenv("XDG_CONFIG_HOME")
    if at_start:
        monkeypatch.setenv("XDG_CONFIG_HOME", at_start)
    subprocess.run([str(exe), "a b.png"], check=True)
    assert (tmp_path / "app.log").read_text() == f"['a b.png'] {expected}\n"
