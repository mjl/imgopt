# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import os
import signal
import time

import pytest

from imgopt import __version__
from imgopt.cli import main
from imgopt.options import UsageError, parse_also, parse_best


@pytest.mark.parametrize(("best", "exclude", "expected"), [
    ([], [], ()),
    (["all"], [], ("avif", "webp", "jxl", "png", "jpg", "gif")),
    (["all,-jxl,-gif"], [], ("avif", "webp", "png", "jpg")),
    ([], ["jxl", "JPEG"], ("avif", "webp", "png", "gif")),   # -x alone implies --best all
    (["webp", "AVIF,webp"], [], ("webp", "avif")),
    (["jpeg-xl", "jpeg"], [], ("jxl", "jpg")),
])
def test_parse_best(best, exclude, expected):
    assert parse_best(best, exclude) == expected


@pytest.mark.parametrize(("best", "exclude"), [(["tiff"], []), (["all"], ["bmp"]), (["jxl"], ["jxl"])])
def test_parse_best_errors(best, exclude):
    with pytest.raises(UsageError):
        parse_best(best, exclude)


def test_parse_also():
    assert parse_also(["webp,jpegxl", "webp"]) == ("webp", "jxl")
    with pytest.raises(UsageError):
        parse_also(["tiff"])


@pytest.mark.parametrize("argv", [
    ["-q", "101", "x"], ["-q", "abc", "x"], ["-j", "0", "x"], ["-s", "1e1", "x"], ["-s", "101", "x"],
    ["--replace", "x"], ["-b", "tiff", "x"], ["--lossy=1", "x"], ["--bogus", "x"],
])
def test_usage_errors(argv, capsys):
    try:
        rc = main(argv)
    except SystemExit as e:
        rc = e.code
    assert rc == 2
    assert capsys.readouterr().err.startswith("imgopt: ")


def test_no_paths(capsys):
    assert main(["-l"]) == 2
    assert "Usage:" in capsys.readouterr().out


def test_no_arguments_suggests(capsys):
    assert main([]) == 1
    assert "Suggested usage" in capsys.readouterr().out


def test_version(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == f"imgopt {__version__}\n"


def test_help(capsys):
    assert main(["-h"]) == 0
    assert "--best LIST" in capsys.readouterr().out


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_terminated_like_ctrl_c(sig, capsys):
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        main(["-V"])
        with pytest.raises(KeyboardInterrupt):
            os.kill(os.getpid(), sig)
            time.sleep(1)
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)
