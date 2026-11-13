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
from typing import Any

from imgopt.options import UsageError, int_range, parse_also, parse_best, percent
from imgopt.settings import Settings

# The options a config file may set, with their built-in defaults. Option
# values are typed Any: they are checked at runtime (validate).
DEFAULTS: dict[str, Any] = {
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


class ConfigError(ValueError):
    pass


@dataclass
class Config:
    path: Path                    # the file, whether it exists or not
    found: bool = False
    defaults: dict[str, Any] = field(default_factory=dict)
    presets: dict[str, dict[str, Any]] = field(default_factory=dict)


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
    cfg.defaults = validate(data, where)
    for name, table in presets.items():
        if not isinstance(table, dict):
            raise ConfigError(f"{where}: presets go in tables, e.g. [preset.{name}]")
        cfg.presets[name] = validate(table, f"{where} [preset.{name}]")
    return cfg


def validate(table: dict, where: str) -> dict[str, Any]:
    """TABLE's option values, validated (errors name WHERE); keys may use
    - or _."""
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


@dataclass
class Resolved:
    """The option values in force, and where each came from."""
    cfg: Config
    preset: str | None
    values: dict[str, Any]
    sources: dict[str, str]
    order: list[str]              # the sources, least specific first

    def settings(self, dry_run: bool = False) -> Settings:
        v = self.values
        s = Settings(
            lossy=v["lossy"], quality=v["quality"], max_effort=v["max"], keep_meta=v["keep-meta"],
            best=parse_best(v["best"], v["exclude"]), also=parse_also(v["also"]), replace=v["replace"],
            min_saving=v["min-saving"], dry_run=dry_run, keep_dates=v["keep-dates"],
        )
        if s.replace and not s.best:
            raise UsageError("--replace needs --best")
        return s

    def jobs(self) -> int:
        return self.values["jobs"] or os.process_cpu_count() or 4

    def show(self) -> str:
        """The settings in force as config-file TOML, each commented with
        where it came from unless that is the built-in default. --best is
        shown with --exclude applied."""
        s = self.settings()
        values = {**self.values, "best": list(s.best), "also": list(s.also), "jobs": self.jobs()}
        sources = {**self.sources, "best": max(self.sources["best"], self.sources["exclude"], key=self.order.index)}
        if sources["jobs"] == "default":
            sources["jobs"] = "CPU count"
        del values["exclude"]
        lines = [f"# config file: {tilde(self.cfg.path)}" + ("" if self.cfg.found else " (not found)")]
        if self.cfg.presets:
            lines.append(f"# presets: {', '.join(self.cfg.presets)}")
        if self.preset:
            lines.append(f"# using preset: {self.preset}")
        lines.append("")
        entries = [(f"{key} = {_toml(value)}", sources[key]) for key, value in values.items()]
        width = max(len(e) for e, _ in entries)
        lines += [e if src == "default" else f"{e:{width}}  # {src}" for e, src in entries]
        return "\n".join(lines)


def _toml(value: object) -> str:
    match value:
        case bool():
            return "true" if value else "false"
        case float():
            return f"{value:g}"
        case list():
            return "[" + ", ".join(f'"{v}"' for v in value) + "]"
    return str(value)


def resolve(cfg: Config, preset: str | None, cli: dict[str, Any]) -> Resolved:
    """Option values in force: built-in defaults, overridden by the config
    file, then by PRESET, then by the command line (CLI)."""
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
    return Resolved(cfg, preset, values, sources, [source for source, _ in layers])
