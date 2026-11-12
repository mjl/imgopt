import json
import struct
import sys
from pathlib import Path

import pytest

from imgopt import files, tools
from imgopt.cli import main

STUB = Path(__file__).with_name("stub_tool.py")
TOOL_NAMES = ["oxipng", "pngquant", "jpegtran", "jpegoptim", "gifsicle", "svgo",
              "avifenc", "cwebp", "gif2webp", "cjxl"]


def jpeg(orientation: int | None = None, big_endian: bool = False, size: int = 1000) -> bytes:
    """Fake JPEG: SOI, JFIF, optional EXIF orientation, padding, EOI."""
    data = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    if orientation is not None:
        o = ">" if big_endian else "<"
        tiff = (b"MM" if big_endian else b"II") + struct.pack(o + "HI", 42, 8)
        tiff += struct.pack(o + "H", 1) + struct.pack(o + "HHIHH", 0x0112, 3, 1, orientation, 0)
        tiff += struct.pack(o + "I", 0)
        app1 = b"Exif\0\0" + tiff
        data += b"\xff\xe1" + struct.pack(">H", len(app1) + 2) + app1
    data += b"\xff\xda" + b"\x00" * (size - len(data) - 4)
    return data + b"\xff\xd9"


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
    home = tmp_path / "home"
    (home / ".Trash").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(files, "TRASH_TOOL", str(tmp_path / "no-trash-tool"))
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
