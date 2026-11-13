import os
import shlex
import subprocess
from pathlib import Path

import pytest

from imgopt import droplet
from imgopt.cli import main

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
