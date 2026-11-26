# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""--install-tools and --check-tools with faked package managers: no real installs, no sudo."""

import subprocess

import pytest

from imgopt import install as inst


class Fake:
    """which() over a fixed set of binaries; subprocess.run recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, present: set[str], rc: int = 0):
        self.present = set(present)
        self.calls: list[list[str]] = []
        self.rc = rc
        fake_which = lambda name: f"/x/{name}" if name in self.present else None
        fake_which.cache_clear = lambda: None
        monkeypatch.setattr(inst, "which", fake_which)
        monkeypatch.setattr(inst.subprocess, "run", self.run)

    def run(self, cmd, **kw):
        self.calls.append(cmd)
        out = "tool v1.2.3 (build 42)" if cmd[-1] in ("--version", "-version") else ""
        return subprocess.CompletedProcess(cmd, self.rc, stdout="", stderr=out)


@pytest.mark.parametrize("present, expected", [
    ({"port", "brew"}, "macports"), ({"port"}, "macports"), ({"brew"}, "brew"), (set(), "manual"),
])
def test_detect(monkeypatch, present, expected):
    Fake(monkeypatch, present)
    assert inst.detect() == expected


def test_macports(monkeypatch, capsys):
    f = Fake(monkeypatch, {"port", "npm"})
    assert inst.install()
    install = next(c for c in f.calls if c[:3] == ["sudo", "/x/port", "-N"] and c[3] == "install")
    assert set(install[4:]) == {"oxipng", "pngquant", "libjpeg-turbo", "jpegoptim", "libjxl",
                                "gifsicle", "libavif", "webp"}
    assert ["sudo", "/x/npm", "install", "-g", "svgo"] in f.calls
    assert not any("/x/brew" in c for c in f.calls)
    assert "MISSING" in capsys.readouterr().out   # nothing really installed


def test_brew(monkeypatch, capsys):
    f = Fake(monkeypatch, {"brew"})
    assert inst.install()
    assert len(f.calls) == 1
    cmd = f.calls[0]
    assert cmd[:2] == ["/x/brew", "install"]
    assert set(cmd[2:]) == {"oxipng", "pngquant", "jpeg-turbo", "jpegoptim", "jpeg-xl", "gifsicle",
                            "svgo", "libavif", "webp"}
    assert "tool check" in capsys.readouterr().out


def test_brew_fails(monkeypatch, capsys):
    Fake(monkeypatch, {"brew"}, rc=1)
    assert not inst.install()
    assert "tool check" not in capsys.readouterr().out


def test_manual_lists_missing(monkeypatch, capsys):
    f = Fake(monkeypatch, {"oxipng", "svgo"})
    assert inst.install()
    assert f.calls == []
    out = capsys.readouterr().out
    lines = [line.split()[0] for line in out.splitlines() if line.startswith("  ")]
    assert lines == [t.binary for t in inst.TOOLS if t.binary not in {"oxipng", "svgo"}]


def test_manual_nothing_missing(monkeypatch, capsys):
    Fake(monkeypatch, {t.binary for t in inst.TOOLS})
    assert inst.install()
    assert "all tools are installed" in capsys.readouterr().out


def rows(out: str) -> dict[str, list[str]]:
    return {r[1]: r for r in (line.split() for line in out.splitlines() if line.startswith("  "))}


def test_check_all_present(monkeypatch, capsys):
    Fake(monkeypatch, {t.binary for t in inst.TOOLS})
    assert inst.check()
    r = rows(capsys.readouterr().out)
    assert r["jpegtran"] == ["ok", "jpegtran", "JPEG", "1.2.3", "/x/jpegtran"]
    assert r["mozjpeg"][0] == "ok"


def test_check_missing(monkeypatch, capsys, caplog):
    Fake(monkeypatch, {t.binary for t in inst.TOOLS} - {"svgo", "cjpegli"})
    assert not inst.check()
    r = rows(capsys.readouterr().out)
    assert r["svgo"][0] == "MISSING"
    assert r["cjpegli"][0] == "missing" and "jpegoptim" in " ".join(r["cjpegli"])
    assert "--install-tools" in caplog.text


def test_check_optional_missing_is_ok(monkeypatch, capsys):
    Fake(monkeypatch, {t.binary for t in inst.TOOLS} - {"cjpegli"})
    assert inst.check()


def test_version_unreadable():
    assert inst._version("/nonexistent/tool", "--version") == "?"


@pytest.mark.parametrize("ok, rc", [(True, 0), (False, 1)])
def test_cli_check_tools(monkeypatch, capsys, ok, rc):
    from imgopt import cli
    monkeypatch.setattr(cli, "check", lambda: ok)
    monkeypatch.setattr(cli, "install", lambda: pytest.fail("installed"))
    assert cli.main(["--check-tools"]) == rc


def test_cli_install_tools(monkeypatch):
    from imgopt import cli
    monkeypatch.setattr(cli, "install", lambda: True)
    assert cli.main(["--install-tools"]) == 0


def test_cli_old_install_flag_gone(capsys):
    from imgopt import cli
    with pytest.raises(SystemExit) as e:
        cli.main(["--install"])
    assert e.value.code == 2
