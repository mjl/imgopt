# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import io
import json
import os
import struct
import sys
from pathlib import Path

import pytest
from PIL import Image

from imgopt import files, optimizers, tools
from imgopt.cli import main

STUB = Path(__file__).with_name("stub_tool.py")
TOOL_NAMES = ["oxipng", "pngquant", "jpegtran", "jpegoptim", "gifsicle", "svgo",
              "avifenc", "cwebp", "gif2webp", "cjxl"]


def exif_block(orientation: int | None = None, make: bytes | None = None, big_endian: bool = False) -> bytes:
    """EXIF APP1 payload with the given Orientation and Make tags."""
    o = ">" if big_endian else "<"
    entries = []
    if make is not None:
        entries.append(struct.pack(o + "HHII", 0x010F, 2, len(make) + 1, 0))   # value patched below
    if orientation is not None:
        entries.append(struct.pack(o + "HHIHH", 0x0112, 3, 1, orientation, 0))
    ifd_end = 8 + 2 + 12 * len(entries) + 4
    if make is not None:
        entries[0] = struct.pack(o + "HHII", 0x010F, 2, len(make) + 1, ifd_end)
    tiff = (b"MM" if big_endian else b"II") + struct.pack(o + "HI", 42, 8)
    tiff += struct.pack(o + "H", len(entries)) + b"".join(entries) + struct.pack(o + "I", 0)
    if make is not None:
        tiff += make + b"\0"
    return b"Exif\0\0" + tiff


def jpeg(orientation: int | None = None, big_endian: bool = False, size: int = 1000,
         make: bytes | None = None) -> bytes:
    """Small real JPEG with optional EXIF, padded to SIZE bytes with a comment."""
    buf = io.BytesIO()
    exif = exif_block(orientation, make, big_endian) if orientation or make else b""
    Image.new("RGB", (16, 16), (200, 50, 50)).save(buf, "JPEG", exif=exif)
    data = buf.getvalue()
    pad = size - len(data) - 4
    assert pad >= 0, "jpeg() size too small"
    at = data.index(b"\xff\xdb")   # before the quantization tables, after APPn
    return data[:at] + b"\xff\xfe" + struct.pack(">H", pad + 2) + b"\0" * pad + data[at:]


@pytest.fixture(autouse=True)
def config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Never read the real ~/.config/imgopt: point XDG_CONFIG_HOME at an
    empty folder; tests write their config to config_home / "imgopt"."""
    home = tmp_path / "xdg"
    (home / "imgopt").mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


class Stubs:
    """The stand-in tools, their call log and the run helper."""

    def __init__(self, bin_dir: Path, log: Path, monkeypatch: pytest.MonkeyPatch):
        self.bin_dir = bin_dir
        self.log = log
        self.mp = monkeypatch

    def calls(self, tool: str | None = None) -> list[list[str]]:
        if not self.log.exists():
            return []
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [c for c in calls if tool is None or c[0] == tool]

    def ratio(self, tool: str, value: str) -> None:
        self.mp.setenv(f"STUB_RATIO_{tool.upper()}", value)

    def remove(self, tool: str) -> None:
        (self.bin_dir / tool).unlink()
        tools.which.cache_clear()

    def run(self, *argv: str, capsys: pytest.CaptureFixture) -> tuple[int, str, str]:
        rc = main(["-j", "2", *argv])
        out, err = capsys.readouterr()
        return rc, out, err


@pytest.fixture
def stubs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stubs:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in TOOL_NAMES:
        exe = bin_dir / name
        exe.write_text(f"#!{sys.executable}\n" + STUB.read_text())
        exe.chmod(0o755)
    monkeypatch.setattr(tools, "EXTRA_PATH", ())
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("STUB_LOG", str(tmp_path / "calls.log"))
    trash = tmp_path / "Trash"
    trash.mkdir()
    monkeypatch.setattr(files, "send2trash", lambda path: os.replace(path, trash / Path(path).name))
    # mozjpeg is in-process: stand in with "no gain" (returns its input)
    monkeypatch.setattr(optimizers.mozjpeg, "optimize", lambda data, copy: data)
    tools.which.cache_clear()
    yield Stubs(bin_dir, tmp_path / "calls.log", monkeypatch)
    tools.which.cache_clear()


@pytest.fixture
def images(tmp_path: Path) -> Path:
    d = tmp_path / "img"
    d.mkdir()
    (d / "a.png").write_bytes(b"\x89PNG" + b"p" * 996)
    (d / "b.jpg").write_bytes(jpeg())
    (d / "c.gif").write_bytes(b"GIF89a" + b"g" * 994)
    (d / "d.svg").write_bytes(b"<svg>" + b" " * 995)
    return d
