# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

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
from typing import Any, Literal, TypeAlias, get_args

from imgopt.options import UsageError, int_range, parse_also, parse_best, perception_quality, percent
from imgopt.report import tilde
from imgopt.settings import Settings

# The options a config file may set, with their built-in defaults. Option
# values are typed Any: they are checked at runtime (validate).
DEFAULTS: dict[str, Any] = {
    "lossy": False,
    "quality": 80,
    "perception-quality": None,   # off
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
    "perception-quality": perception_quality,
    "min-saving": percent,
    "jobs": int_range("jobs", 1, None),
}
_LISTS: dict[str, Callable[[list[str]], object]] = {
    "best": lambda v: parse_best(v, []),
    "exclude": lambda v: parse_best(["all"], v),
    "also": parse_also,
}


# Where an option value comes from; a preset's name is Resolved.preset
Source: TypeAlias = Literal["default", "config", "preset", "command line"]
SOURCES: tuple[Source, ...] = get_args(Source)   # least specific first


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
        off = key == "perception-quality" and value == "off"   # the one number that can be turned off
        if isinstance(value, bool) or not isinstance(value, int | float) and not off:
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
    sources: dict[str, Source]

    def _parsed(self) -> dict[str, Any]:
        """The values in force, checked, by config key: best (with exclude
        applied) and also as tuples of formats, exclude dropped."""
        v = self.values
        parsed = {**v, "best": parse_best(v["best"], v["exclude"]), "also": parse_also(v["also"])}
        del parsed["exclude"]
        if parsed["perception-quality"] is None:   # off: left out, as before there was -Q
            del parsed["perception-quality"]
        if parsed["replace"] and not parsed["best"]:
            raise UsageError("--replace needs --best")
        return parsed

    def settings(self, dry_run: bool = False) -> Settings:
        # Settings' fields are the option names with _ for -, so no mapping
        # to maintain here
        parsed = self._parsed()
        del parsed["jobs"]   # not a setting: see jobs()
        if "perception-quality" in parsed:   # -Q implies -l
            parsed["lossy"] = True
        return Settings(**{k.replace("-", "_"): v for k, v in parsed.items()}, dry_run=dry_run)

    def options(self) -> dict[str, Any]:
        """The values in force as optimize_all options (best with exclude
        applied)."""
        return {k.replace("-", "_"): list(v) if isinstance(v, tuple) else v for k, v in self._parsed().items()}

    def jobs(self) -> int:
        if self.values["jobs"]:
            return self.values["jobs"]
        cores = os.cpu_count() or 4
        # --max: the tools at their slowest settings (oxipng, zopfli, the
        # encoders) use several threads each; a job per core would swamp the
        # machine
        return max(1, cores // 2) if self.values["max"] else cores

    def show(self) -> str:
        """The settings in force as config-file TOML, each commented with
        where it came from unless that is the built-in default. --best is
        shown with --exclude applied."""
        values = {**self._parsed(), "jobs": self.jobs()}
        best = max(self.sources["best"], self.sources["exclude"], key=SOURCES.index)
        labels: dict[str, str] = {**self.sources, "best": best}
        for key, src in labels.items():
            if src == "preset":
                labels[key] = f"preset {self.preset}"
        if labels["jobs"] == "default":
            labels["jobs"] = "CPU count"
        lines = [f"# config file: {tilde(self.cfg.path)}" + ("" if self.cfg.found else " (not found)")]
        if self.cfg.presets:
            lines.append(f"# presets: {', '.join(self.cfg.presets)}")
        if self.preset:
            lines.append(f"# using preset: {self.preset}")
        lines.append("")
        entries = [(f"{key} = {_toml(value)}", labels[key]) for key, value in values.items()]
        width = max(len(e) for e, _ in entries)
        lines += [e if src == "default" else f"{e:{width}}  # {src}" for e, src in entries]
        return "\n".join(lines)


def _toml(value: object) -> str:
    match value:
        case bool():
            return "true" if value else "false"
        case float():
            return f"{value:g}"
        case list() | tuple():
            return "[" + ", ".join(f'"{v}"' for v in value) + "]"
    return str(value)


def resolve(cfg: Config, preset: str | None, cli: dict[str, Any]) -> Resolved:
    """Option values in force: built-in defaults, overridden by the config
    file, then by PRESET, then by the command line (CLI)."""
    layers: list[tuple[Source, dict[str, Any]]] = [("default", DEFAULTS), ("config", cfg.defaults)]
    if preset is not None:
        if preset not in cfg.presets:
            have = ", ".join(cfg.presets) or f"none in {tilde(cfg.path)}"
            raise ConfigError(f"unknown preset '{preset}' (presets: {have})")
        layers.append(("preset", cfg.presets[preset]))
    layers.append(("command line", cli))
    values: dict[str, Any] = {}
    sources: dict[str, Source] = {}
    for source, layer in layers:
        for key, value in layer.items():
            values[key], sources[key] = value, source
    return Resolved(cfg, preset, values, sources)
