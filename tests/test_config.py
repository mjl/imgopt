# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import dataclasses
import tomllib
from pathlib import Path

import pytest

from imgopt.cli import main
from imgopt.config import DEFAULTS, Config, default_path, resolve
from imgopt.settings import Settings

CONFIG = """
quality = 70
min-saving = 10
best = "all"

[preset.web]
lossy = true
exclude = "jxl"
jobs = 3

[preset.print]
keep_meta = true
best = "none"
"""


@pytest.fixture
def config(config_home: Path) -> Path:
    path = config_home / "imgopt" / "config.toml"
    path.write_text(CONFIG)
    return path


def shown(capsys, *argv: str) -> dict:
    """--show-config's output, parsed (it is valid TOML)."""
    assert main([*argv, "--show-config"]) == 0
    return tomllib.loads(capsys.readouterr().out)


def test_default_path(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_path() == tmp_path / "imgopt" / "config.toml"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative")    # ignored, as the XDG spec says
    assert default_path() == Path.home() / ".config" / "imgopt" / "config.toml"


def test_defaults_match_settings():
    assert resolve(Config(Path("none")), None, {}).settings() == Settings()


def test_no_config_file(capsys):
    assert main(["--show-config"]) == 0
    out = capsys.readouterr().out
    assert "config.toml (not found)" in out
    assert tomllib.loads(out) == {
        "lossy": False, "quality": 80, "max": False, "keep-meta": False, "best": [], "also": [],
        "replace": False, "min-saving": 0, "keep-dates": False, "jobs": tomllib.loads(out)["jobs"],
    }
    assert "# CPU count" in out


def test_config_defaults(config, capsys):
    main(["--show-config"])
    out = capsys.readouterr().out
    assert "quality = 70" in out and "# config" in out
    assert "# presets: web, print" in out
    s = tomllib.loads(out)
    assert (s["quality"], s["min-saving"], s["best"], s["lossy"]) == (70, 10, ["avif", "webp", "jxl", "png", "jpg", "gif"], False)


def test_preset_overrides_config(config, capsys):
    s = shown(capsys, "-p", "web")
    assert (s["lossy"], s["quality"], s["best"], s["jobs"]) == (True, 70, ["avif", "webp", "png", "jpg", "gif"], 3)
    s = shown(capsys, "--preset", "print")
    assert (s["keep-meta"], s["best"]) == (True, [])


def test_command_line_overrides_preset(config, capsys):
    s = shown(capsys, "-p", "web", "--no-lossy", "-q", "50", "-b", "webp", "-j", "1")
    assert (s["lossy"], s["quality"], s["best"], s["jobs"]) == (False, 50, ["webp"], 1)
    main(["-p", "web", "-q", "50", "--show-config"])
    out = capsys.readouterr().out
    assert "# using preset: web" in out
    assert "# command line" in out and "# preset web" in out


def test_best_none_on_command_line(config, capsys):
    assert shown(capsys, "-b", "none")["best"] == []
    assert shown(capsys, "-a", "webp,none,avif")["also"] == ["avif"]


def test_shown_config_round_trips(config, capsys, tmp_path):
    out = tmp_path / "shown.toml"
    main(["-p", "web", "-s", "2.5", "--show-config"])
    out.write_text(capsys.readouterr().out)
    assert shown(capsys, "-c", str(out)) == shown(capsys, "-p", "web", "-s", "2.5")


def test_config_applies_to_run(stubs, images, config, capsys):
    rc, _, _ = stubs.run("-p", "web", "-b", "none", str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert "--quality=50-70" in [a for c in stubs.calls("pngquant") for a in c]


@pytest.mark.parametrize(("text", "message"), [
    ("qualty = 70", "unknown option 'qualty'"),
    ("quality = 101", "quality must be 0-100"),
    ('quality = "high"', "quality: must be a number"),
    ("jobs = 0", "jobs must be a positive number"),
    ("min-saving = -1", "min-saving must be a percentage"),
    ('lossy = "yes"', "lossy: must be true or false"),
    ('best = "tiff"', "unknown format 'tiff'"),
    ("also = [1]", "also: must be a string or a list of strings"),
    ("replace = true", "--replace needs --best"),
    ("[preset.web]\nquality = 101", "[preset.web]: quality must be 0-100"),
    ("preset = 1", "presets go in tables"),
    ("[preset]\nweb = 1", "presets go in tables, e.g. [preset.web]"),
    ("quality = ", "config.toml: Invalid value"),
])
def test_config_errors(config, capsys, text, message):
    config.write_text(text)
    assert main(["--show-config"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("imgopt: ") and message in err


def test_unknown_preset(config, capsys):
    assert main(["-p", "nope", "x"]) == 2
    assert "unknown preset 'nope' (presets: web, print)" in capsys.readouterr().err


def test_missing_config_file(capsys, tmp_path):
    assert main(["--config", str(tmp_path / "nope.toml"), "--show-config"]) == 2
    assert "nope.toml: no such file" in capsys.readouterr().err


def test_settings_named_as_options():
    """Resolved.settings() builds Settings from the option names."""
    fields = {f.name for f in dataclasses.fields(Settings)}
    assert fields == {k.replace("-", "_") for k in DEFAULTS} - {"exclude", "jobs"} | {"dry_run"}


def test_options():
    cfg = Config(Path("x.toml"), presets={"web": {"best": ["all"], "exclude": ["jxl"], "max": True}})
    options = resolve(cfg, "web", {"quality": 60}).options()
    assert options["best"] == ["avif", "webp", "png", "jpg", "gif"] and "exclude" not in options
    assert options["max"] and options["quality"] == 60 and options["keep_meta"] is False


@pytest.mark.parametrize(("given", "cores", "jobs"), [
    ({}, 8, 8),
    ({"max": True}, 8, 4),
    ({"max": True}, 1, 1),
    ({"max": True, "jobs": 6}, 8, 6),   # given: as given
])
def test_jobs(monkeypatch, given, cores, jobs):
    """--max halves the default jobs: its tools use several threads each."""
    monkeypatch.setattr("os.cpu_count", lambda: cores)
    assert resolve(Config(Path("none")), None, given).jobs() == jobs
