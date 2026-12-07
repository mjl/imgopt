# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""Option values shared by the command line and the config file: parsing
and validation."""

import argparse
import re

from imgopt.settings import FORMATS


class UsageError(ValueError):
    pass


def int_range(name: str, lo: int, hi: int | None):
    def parse(value: str) -> int:
        if not value.isdigit() or int(value) < lo or (hi is not None and int(value) > hi):
            raise argparse.ArgumentTypeError(f"{name} must be {lo}-{hi}" if hi is not None
                                             else f"{name} must be a positive number")
        return int(value)
    return parse


def perception_quality(value: str) -> int | None:
    """-Q: a target SSIMULACRA2 score, or "off" (None)."""
    return None if value == "off" else int_range("perception-quality", 30, 95)(value)


def percent(value: str) -> float:
    if not re.fullmatch(r"\d+(\.\d*)?|\.\d+", value) or float(value) > 100:
        raise argparse.ArgumentTypeError("min-saving must be a percentage, 0-100")
    return float(value)


def _tokens(lists: list[str]) -> list[str]:
    """Format names from comma-separated LISTS, lowercased, jpegxl -> jxl,
    jpeg -> jpg."""
    names = [re.sub(r"jpeg-*xl", "jxl", t) for v in lists for t in v.lower().replace(",", " ").split()]
    return [re.sub(r"^(-?)jpeg$", r"\1jpg", t) for t in names]


def parse_best(best: list[str], exclude: list[str]) -> tuple[str, ...]:
    """--best/--exclude: expand "all", drop "-fmt" entries and exclusions,
    dedupe; "none" drops what came before it. --exclude alone implies
    --best all."""
    if not best and not exclude:
        return ()
    include: list[str] = []
    excluded: set[str] = set()
    none = False
    for t in _tokens(best or ["all"]):
        if t == "all":
            include += FORMATS
        elif t == "none":
            include, none = [], True
        elif t in FORMATS:
            include.append(t)
        elif t.startswith("-") and t[1:] in FORMATS:
            excluded.add(t[1:])
        else:
            raise UsageError(f"unknown format '{t}' (use {', '.join(FORMATS)}, all, none)")
    for t in _tokens(exclude):
        if t not in FORMATS:
            raise UsageError(f"unknown format '{t}' (use {', '.join(FORMATS)})")
        excluded.add(t)
    formats = tuple(dict.fromkeys(t for t in include if t not in excluded))
    if not formats and not none:
        raise UsageError("--best: nothing left after exclusions")
    return formats


def parse_also(also: list[str]) -> tuple[str, ...]:
    """--also: formats to always write; "none" drops what came before it."""
    formats: list[str] = []
    for t in _tokens(also):
        if t == "none":
            formats = []
        elif t in FORMATS:
            formats.append(t)
        else:
            raise UsageError(f"unknown --also format '{t}' (use {', '.join(FORMATS)}, none)")
    return tuple(dict.fromkeys(formats))
