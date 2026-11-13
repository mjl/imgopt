"""Config file: defaults for the command-line options, and named presets
that override them.

    # ~/.config/imgopt/config.toml
    quality = 70
    min-saving = 10

    [preset.web]
    lossy = true
    best = "all"
    exclude = "jxl"
"""

import argparse
import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from imgopt.options import UsageError, int_range, parse_also, parse_best, percent

# The options a config file may set, with their built-in defaults
DEFAULTS: dict[str, object] = {
    "lossy": False,
    "quality": 80,
    "max": False,
    "keep-meta": False,
    "best": [],
    "exclude": [],
    "also": [],
    "replace": False,
    "min-saving": 0.0,
    "keep-dates": False,
    "jobs": None,      # CPU count
}

_NUMBERS: dict[str, Callable[[str], object]] = {
    "quality": int_range("quality", 0, 100),
    "min-saving": percent,
    "jobs": int_range("jobs", 1, None),
}
_LISTS: dict[str, Callable[[list[str]], object]] = {
    "best": lambda v: parse_best(v, []),
    "exclude": lambda v: parse_best(["all"], v),
    "also": parse_also,
}


class ConfigError(Exception):
    pass


@dataclass
class Config:
    path: Path                    # the file, whether it exists or not
    found: bool = False
    defaults: dict[str, object] = field(default_factory=dict)
    presets: dict[str, dict[str, object]] = field(default_factory=dict)


def default_path() -> Path:
    """$XDG_CONFIG_HOME/imgopt/config.toml, by default ~/.config/..."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(base):   # the XDG spec says to ignore relative paths
        base = os.path.expanduser("~/.config")
    return Path(base) / "imgopt" / "config.toml"


def tilde(path: Path) -> str:
    home = os.path.expanduser("~")
    s = str(path)
    return "~" + s.removeprefix(home) if s == home or s.startswith(home + os.sep) else s


def load(path: Path | None = None) -> Config:
    """The config at PATH (--config, must exist), else the default file if
    there is one."""
    explicit = path is not None
    cfg = Config(path or default_path())
    where = tilde(cfg.path)
    try:
        with open(cfg.path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        if explicit:
            raise ConfigError(f"{where}: no such file") from None
        return cfg
    except OSError as e:
        raise ConfigError(f"{where}: {e.strerror}") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{where}: {e}") from None
    cfg.found = True
    presets = data.pop("preset", {})
    if not isinstance(presets, dict):
        raise ConfigError(f"{where}: presets go in tables, e.g. [preset.web]")
    cfg.defaults = _options(data, where)
    for name, table in presets.items():
        if not isinstance(table, dict):
            raise ConfigError(f"{where}: presets go in tables, e.g. [preset.{name}]")
        cfg.presets[name] = _options(table, f"{where} [preset.{name}]")
    return cfg


def _options(table: dict, where: str) -> dict[str, object]:
    """TABLE's option values, validated; keys may use - or _."""
    options = {}
    for raw, value in table.items():
        key = raw.replace("_", "-")
        try:
            options[key] = _value(key, value)
        except (UsageError, argparse.ArgumentTypeError) as e:
            raise ConfigError(f"{where}: {e}") from None
        except ValueError as e:
            raise ConfigError(f"{where}: {key}: {e}") from None
    return options


def _value(key: str, value: object) -> object:
    if key not in DEFAULTS:
        raise UsageError(f"unknown option '{key}' (known: {', '.join(DEFAULTS)})")
    if key in _NUMBERS:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("must be a number")
        return _NUMBERS[key](str(value))
    if key in _LISTS:
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise ValueError('must be a string or a list of strings, e.g. "avif,webp" or ["avif", "webp"]')
        _LISTS[key](values)
        return values
    if not isinstance(value, bool):
        raise ValueError("must be true or false")
    return value


def resolve(cfg: Config, preset: str | None, cli: dict[str, object]) -> tuple[dict[str, object], dict[str, str]]:
    """Option values in force: built-in defaults, overridden by the config
    file, then by PRESET, then by the command line (CLI). Also returns
    where each value came from."""
    layers = [("default", DEFAULTS), ("config", cfg.defaults)]
    if preset is not None:
        if preset not in cfg.presets:
            have = ", ".join(cfg.presets) or f"none in {tilde(cfg.path)}"
            raise ConfigError(f"unknown preset '{preset}' (presets: {have})")
        layers.append((f"preset {preset}", cfg.presets[preset]))
    layers.append(("command line", cli))
    values, sources = {}, {}
    for source, layer in layers:
        for key, value in layer.items():
            values[key], sources[key] = value, source
    return values, sources
