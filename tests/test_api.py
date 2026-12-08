# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import inspect
import threading
from typing import get_args

import pytest

import imgopt
from imgopt.api import Format, Options
from imgopt.config import DEFAULTS
from imgopt.pipeline import process_all
from imgopt.settings import FORMATS, Settings


def oxipng_calls(stubs) -> int:
    return len(stubs.calls("oxipng"))


def test_optimize(stubs, images):
    r = imgopt.optimize(images / "a.png")
    assert (r.path, r.before, r.after, r.saved, r.ok) == (str(images / "a.png"), 1000, 900, 100, True)
    assert (r.converted, r.copies, r.warnings) == (None, [], [])
    assert (images / "a.png").stat().st_size == 900


def test_options(stubs, images):
    stubs.ratio("cwebp", "0.5")
    stubs.ratio("avifenc", "0.6")
    r = imgopt.optimize(str(images / "a.png"), lossy=True, quality=60, best=("webp",), also={"avif"},
                        keep_meta=True)
    assert "--quality=40-60" in [a for c in stubs.calls("pngquant") for a in c]
    assert "--strip" not in [a for c in stubs.calls("oxipng") for a in c]
    assert r.converted == str(images / "a.webp") and (images / "a.webp").exists()
    assert r.copies == [str(images / "a.avif")] and (images / "a.avif").exists()
    assert r.after == (images / "a.webp").stat().st_size


def test_dry_run(stubs, images):
    r = imgopt.optimize(images / "a.png", dry_run=True)
    assert r.saved == 100
    assert (images / "a.png").stat().st_size == 1000


def test_warnings_are_collected(stubs, images, caplog):
    (images / "a.webp").write_bytes(b"mine")
    r = imgopt.optimize(images / "a.png", best=["webp"])
    assert r.converted is None
    assert r.warnings == [f"{images}/a.webp exists, not overwriting (would be 810 bytes)"]
    assert r.warnings[0] in caplog.text                  # and logged


@pytest.mark.parametrize(("options", "message"), [
    ({"quality": 101}, "quality must be 0-100"),
    ({"lossy": "yes"}, "lossy: must be true or false"),
    ({"replace": True}, "--replace needs --best"),
    ({"preset": "web"}, "unknown preset 'web'"),
    ({"best": "webp"}, "best: must be a collection of formats"),
    ({"also": 1}, "also: must be a collection of formats"),
    ({"exclude": ["tiff"]}, "unknown format 'tiff'"),
])
def test_bad_options(stubs, images, options, message):
    with pytest.raises(ValueError, match=message):
        imgopt.optimize(images / "a.png", **options)
    assert not stubs.calls()


def test_unknown_option(stubs, images):
    with pytest.raises(ValueError, match="unknown option 'qualty'"):
        imgopt.optimize(images / "a.png", qualty=70)


def test_bad_paths(stubs, images):
    (images / "notes.txt").write_text("x")
    with pytest.raises(ValueError, match="not a PNG"):
        imgopt.optimize(images / "notes.txt")
    with pytest.raises(FileNotFoundError):
        imgopt.optimize(images / "nope.png")
    with pytest.raises(IsADirectoryError):
        imgopt.optimize(images)
    with pytest.raises(FileNotFoundError):
        imgopt.optimize_all([images, images / "nope"])
    assert not stubs.calls()


def test_missing_tool_is_logged(stubs, images, caplog):
    stubs.remove("svgo")
    r = imgopt.optimize(images / "d.svg")
    assert r.saved == 0
    assert "svgo not found" in caplog.text


def test_empty_file(stubs, images):
    (images / "empty.png").write_bytes(b"")
    r = imgopt.optimize(images / "empty.png")
    assert (r.before, r.after, r.ok) == (0, 0, True)


def test_config_only_with_preset(stubs, images, config_home):
    (config_home / "imgopt" / "config.toml").write_text("quality = 70\n[preset.web]\nlossy = true\n")
    imgopt.optimize(images / "a.png", lossy=True)
    assert "--quality=60-80" in [a for c in stubs.calls("pngquant") for a in c]   # built-in default
    imgopt.optimize(images / "a.png", preset="web")
    assert "--quality=50-70" in [a for c in stubs.calls("pngquant") for a in c]


def test_optimize_all(stubs, images):
    results = list(imgopt.optimize_all([images], jobs=2))
    assert sorted(r.path for r in results) == [str(images / n) for n in ("a.png", "b.jpg", "c.gif", "d.svg")]
    assert all(r.saved > 0 for r in results)


def test_optimize_all_progress(stubs, images):
    (images / "empty.png").write_bytes(b"")
    steps = []
    lock = threading.Lock()

    def progress(path, step):
        with lock:
            steps.append((path, step))

    results = imgopt.optimize_all([images], jobs=2, progress=progress, best=["webp"])
    assert not stubs.calls()                                  # nothing done until iterated
    by_path = {r.path: r for r in results}
    names = [str(images / n) for n in ("a.png", "b.jpg", "c.gif", "d.svg", "empty.png")]
    assert sorted(by_path) == sorted(names)
    assert by_path[str(images / "empty.png")].before == 0
    assert by_path[str(images / "a.png")].saved > 0
    for name in names:
        mine = [step for path, step in steps if path == name]
        assert mine[-1] is None                               # done, last
    assert (str(images / "a.png"), "optimizing") in steps
    assert (str(images / "a.png"), "trying webp") in steps


def test_optimize_all_checks_before_iterating(stubs, images):
    with pytest.raises(ValueError, match="quality must be 0-100"):
        imgopt.optimize_all([images], quality=101)
    with pytest.raises(FileNotFoundError):
        imgopt.optimize_all([images / "nope.png"])
    assert not stubs.calls()


def test_optimize_all_stops_early(stubs, tmp_path):
    for i in range(20):
        (tmp_path / f"{i}.png").write_bytes(b"p" * 1000)
    results = imgopt.optimize_all([tmp_path], jobs=1)
    next(results)
    results.close()
    assert oxipng_calls(stubs) <= 2


def test_leaving_the_loop_drops_pending_files(stubs, tmp_path):
    names = []
    for i in range(20):
        (tmp_path / f"{i}.png").write_bytes(b"p" * 1000)
        names.append(str(tmp_path / f"{i}.png"))
    for _ in process_all(names, Settings(), jobs=1):
        break
    assert oxipng_calls(stubs) <= 2


def test_public_names():
    assert imgopt.__all__ == ["Cancel", "Options", "Result", "__version__", "optimize", "optimize_all"]


def test_format_names():
    assert get_args(Format) == FORMATS


def test_options_match_config():
    """Every config option is an option of the API (jobs: of optimize_all)."""
    keys = set(Options.__annotations__) | {"jobs"}
    assert keys == {k.replace("-", "_") for k in DEFAULTS} | {"dry_run", "preset", "config"}
    assert "jobs" in inspect.signature(imgopt.optimize_all).parameters


def test_progress_type_exported():
    import imgopt.api
    import imgopt.pipeline
    assert imgopt.api.Progress is imgopt.pipeline.Progress
