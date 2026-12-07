# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias, get_args

# TypeAlias, not the type statement: that needs Python 3.12
Format: TypeAlias = Literal["avif", "webp", "jxl", "png", "jpg", "gif"]   # conversion targets
FORMATS: tuple[Format, ...] = get_args(Format)


def file_type(path: Path) -> str:
    """PATH's format by its extension, named as in FORMATS (jpeg: jpg)."""
    ext = path.suffix.lower().removeprefix(".")
    return "jpg" if ext == "jpeg" else ext


@dataclass(frozen=True)
class Settings:
    """The options for processing files; fields named as the options, with _
    for - (config.Resolved.settings relies on that)."""

    lossy: bool = False
    quality: int = 80
    perception_quality: int | None = None   # -Q: a target SSIMULACRA2 score, replacing quality
    max: bool = False               # slowest, strongest settings
    keep_meta: bool = False
    best: tuple[str, ...] = ()      # formats to try; the smallest wins
    also: tuple[str, ...] = ()      # formats to always write
    replace: bool = False
    min_saving: float = 0.0         # percent
    dry_run: bool = False
    keep_dates: bool = False
