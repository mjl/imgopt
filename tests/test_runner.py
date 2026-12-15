# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import time

import pytest

from imgopt.gui.runner import (
    Info,
    Kind,
    Row,
    Runner,
    State,
    Totals,
    preset_values,
    presets,
    run_options,
    size_text,
)
from imgopt.report import Result


@pytest.fixture
def runner():
    return Runner()


def done(runner: Runner) -> list[Row]:
    assert runner.wait(30)
    return runner.rows


def test_folder(stubs, images, runner):
    runner.submit([str(images)], {"jobs": 2})
    rows = done(runner)
    assert sorted(r.path for r in rows) == [str(images / n) for n in ("a.png", "b.jpg", "c.gif", "d.svg")]
    by_name = {r.path.rsplit("/", 1)[1]: r for r in rows}
    assert all(r.state is State.DONE for r in rows)
    assert (by_name["a.png"].before, by_name["a.png"].after) == (1000, 900)
    assert by_name["a.png"].saved == pytest.approx(10)
    assert by_name["a.png"].status == "Optimized"
    changed, messages = runner.poll()
    assert changed == [0, 1, 2, 3]
    assert messages == []
    assert runner.poll() == ([], [])
    assert runner.summary().startswith("4 files: ")
    assert not runner.running


def test_progress(stubs, images, runner):
    seen = []
    runner._progress = lambda path, step: seen.append(step) or Runner._progress(runner, path, step)
    runner.submit([str(images / "a.png")], {"best": ["webp"]})
    done(runner)
    assert "optimizing" in seen and "trying webp" in seen


def test_again_resets_rows(stubs, images, runner):
    runner.submit([str(images)], {})
    done(runner)
    runner.submit([str(images / "a.png")], {"dry_run": True})
    rows = done(runner)
    assert len(rows) == 4
    a = next(r for r in rows if r.path.endswith("a.png"))
    assert a.dry_run and a.status == "Optimized (dry run)"
    assert a.before == 900                              # optimized by the first run


def test_bad_options(stubs, images, runner):
    runner.submit([str(images)], {"quality": 101})
    rows = done(runner)
    assert {r.state for r in rows} == {State.STOPPED}
    assert runner.poll()[1] == ["imgopt: quality must be 0-100"]
    assert not stubs.calls()


def test_messages(stubs, images, runner):
    stubs.remove("svgo")
    runner.submit([str(images / "missing.png"), str(images)], {})
    done(runner)
    messages = runner.poll()[1]
    assert any("missing.png: no such file or directory" in m for m in messages)
    assert any("svgo not found" in m for m in messages)


def test_stop(stubs, tmp_path, runner):
    for i in range(20):
        (tmp_path / f"{i:02}.png").write_bytes(b"p" * 1000)
    runner.submit([str(tmp_path)], {"jobs": 1})
    runner.submit([str(tmp_path / "00.png")], {"jobs": 1})   # queued, dropped by stop
    deadline = time.monotonic() + 30
    while not any(r.state is State.DONE for r in runner.rows) and time.monotonic() < deadline:
        time.sleep(0.01)
    runner.stop()
    rows = done(runner)
    states = [r.state for r in rows]
    assert State.STOPPED in states
    assert states.count(State.DONE) <= 3
    assert len(stubs.calls("oxipng")) <= 3
    runner.submit([str(tmp_path / "19.png")], {})        # runs again after a stop
    done(runner)
    assert rows[19].state is State.DONE


def test_stop_kills_tools(stubs, tmp_path, runner):
    """Stop doesn't wait for slow tools (max effort): they are terminated,
    and the files left as they were."""
    stubs.mp.setenv("STUB_SLEEP_OXIPNG", "60")
    for i in range(4):
        (tmp_path / f"{i}.png").write_bytes(b"p" * 1000)
    runner.submit([str(tmp_path)], {"jobs": 2})
    deadline = time.monotonic() + 30
    while len(stubs.calls("oxipng")) < 2 and time.monotonic() < deadline:   # both jobs in oxipng
        time.sleep(0.01)
    started = time.monotonic()
    runner.stop()
    rows = done(runner)
    assert time.monotonic() - started < 5
    assert {r.state for r in rows} == {State.STOPPED}
    assert all((tmp_path / f"{i}.png").read_bytes() == b"p" * 1000 for i in range(4))
    assert runner.poll()[1] == []                      # no warnings about failed tools


def test_running_started(stubs, images, runner):
    runner.submit([str(images / "a.png")], {})
    (row,) = done(runner)
    assert row.started is not None


def test_resume(stubs, tmp_path, runner):
    """Continue: the files stopped and the drops dropped run again, with the
    options given then."""
    stubs.mp.setenv("STUB_SLEEP_OXIPNG", "60")
    for i in range(3):
        (tmp_path / f"{i}.png").write_bytes(b"p" * 1000)
    (tmp_path / "later").mkdir()
    (tmp_path / "later" / "x.png").write_bytes(b"p" * 1000)
    runner.submit([str(tmp_path / f"{i}.png") for i in range(3)], {"jobs": 1})
    runner.submit([str(tmp_path / "later")], {})          # queued: dropped by stop
    deadline = time.monotonic() + 30
    while not stubs.calls("oxipng") and time.monotonic() < deadline:
        time.sleep(0.01)
    runner.stop()
    done(runner)
    assert runner.can_resume()
    stubs.mp.setenv("STUB_SLEEP_OXIPNG", "0")
    runner.resume({"dry_run": True})
    rows = done(runner)
    assert sorted(r.path.rsplit("/", 1)[1] for r in rows) == ["0.png", "1.png", "2.png", "x.png"]
    assert all(r.state is State.DONE and r.dry_run for r in rows)
    assert not runner.can_resume()


def test_redo(stubs, images, runner):
    """Redo: the files done run again, as they are now, with the options
    given then. A converted file's original runs if it was kept; else
    nothing does when imgopt doesn't take the converted copy's format."""
    runner.submit([str(images / "c.gif"), str(images / "d.svg")], {})
    done(runner)
    stubs.ratio("cwebp", "0.5")
    runner.submit([str(images / "a.png")], {"best": ["webp"], "replace": True})   # original to the Trash
    (images / "e.png").write_bytes((images / "a.png").read_bytes())
    runner.submit([str(images / "e.png")], {"best": ["webp"]})                    # original kept
    rows = done(runner)
    assert not runner.can_resume() and runner.can_redo()
    a, e = (next(r for r in rows if r.path.endswith(n)) for n in ("a.png", "e.png"))
    assert a.result.converted and e.result.converted and e.result.kept
    runner.redo({"dry_run": True})
    rows = done(runner)
    redone = sorted(r.path.rsplit("/", 1)[1] for r in rows if r.dry_run)
    assert redone == ["c.gif", "d.svg", "e.png"]
    assert a in rows and not a.dry_run   # untouched
    assert all(r.state is State.DONE for r in rows)


def test_redo_converted_copy(stubs, images, runner):
    """With the original gone, a converted copy that imgopt takes runs, and
    the row moves to it; one with a row of its own runs once, in that row."""
    for name, copy in (("x.png", "x.gif"), ("y.png", "y.jpg")):
        runner.rows.append(Row(str(images / name), 100, State.DONE,
                               result=Result(str(images / name), 100, 50, converted=str(images / copy))))
        runner._index[str(images / name)] = len(runner.rows) - 1
    (images / "x.gif").write_bytes(b"GIF89a" + b"g" * 94)
    (images / "y.jpg").write_bytes((images / "b.jpg").read_bytes())
    runner.submit([str(images / "y.jpg")], {})
    done(runner)
    runner.redo({"dry_run": True})
    rows = done(runner)
    assert [r.path.rsplit("/", 1)[1] for r in rows] == ["x.gif", "y.png", "y.jpg"]
    assert [r.dry_run for r in rows] == [True, False, True]
    assert runner._index == {r.path: i for i, r in enumerate(rows)}
    assert rows[0].before == 100


def test_clear(stubs, images, runner):
    runner.submit([str(images)], {})
    done(runner)
    runner.clear()
    assert runner.rows == [] and runner.summary() == ""


@pytest.mark.parametrize(("result", "dry_run", "status"), [
    (Result("a.png", 100, 50, converted="a.webp", kept=90), False, "→ a.webp, original kept"),
    (Result("a.png", 100, 50, converted="a.webp"), False, "→ a.webp, original to Trash"),
    (Result("a.png", 100, 100, ok=False), False, "Failed"),
    (Result("a.png", 100, 100), True, "No gain (dry run)"),
])
def test_status(result, dry_run, status):
    assert Row("a.png", 100, State.DONE, result=result, dry_run=dry_run).status == status


def test_status_running():
    assert Row("a.png", 100, State.RUNNING, step="trying avif").status == "Trying avif"
    assert Row("a.png", 100).status == "Waiting"


@pytest.mark.parametrize(("row", "badge"), [
    (Row("a.png", 100), (Kind.WAITING, "", [])),
    (Row("a.png", 100, State.STOPPED), (Kind.STOPPED, "", [])),
    (Row("a.png", 100, State.RUNNING, step="trying avif"), (Kind.RUNNING, "", [(Info.STEP, "Trying avif")])),
    (Row("a.png", 100, State.DONE, result=Result("a.png", 100, 50)), (Kind.OPTIMIZED, "", [])),
    (Row("a.png", 1000, State.DONE, result=Result("a.png", 1000, 990)), (Kind.OPTIMIZED, "", [])),
    (Row("a.jpeg", 1000, State.DONE, result=Result("a.jpeg", 1000, 991, "[q72, score 80.1]")),
     (Kind.NO_GAIN, "", [(Info.NOTE, "q72, score 80.1")])),
    (Row("a.png", 100, State.DONE, result=Result("a.png", 100, 100), dry_run=True), (Kind.NO_GAIN, "", [(Info.DRY_RUN, "dry run")])),
    (Row("a.png", 100, State.DONE, result=Result("a.png", 100, 100, ok=False)), (Kind.FAILED, "", [])),
    (Row("a.png", 100, State.DONE, result=Result("a.png", 100, 50, converted="a.webp"), dry_run=True),
     (Kind.CONVERTED, "", [(Info.FORMAT, "PNG → WEBP"), (Info.TRASHED, "original in Trash"),
                          (Info.DRY_RUN, "dry run")])),
    (Row("a.png", 100, State.DONE, result=Result("a.png", 100, 50, kept=90, converted="a.jpg", copies=["a.avif"])),
     (Kind.CONVERTED, "", [(Info.FORMAT, "PNG → JPG"), (Info.KEPT, "original kept"),
                          (Info.COPIES, "also AVIF")])),
])
def test_badge(row, badge):
    assert row.badge == badge


def test_short_warnings():
    result = Result("/p/img/a.png", 100, 90, warnings=["/p/img/a.webp exists, not overwriting (would be 80 bytes)"])
    row = Row("/p/img/a.png", 100, State.DONE, result=result)
    assert row.short_warnings == ["a.webp exists, not overwriting (80b)"]
    assert row.warnings == result.warnings                 # the tooltip: in full


def test_totals(runner):
    assert runner.totals() == Totals(0, 0, 0, False, 0, 0)
    runner.rows = [
        Row("a.png", 1000, State.DONE, result=Result("a.png", 1000, 600), dry_run=True),
        Row("b.png", 500, State.DONE, result=Result("b.png", 500, 400), dry_run=True),
        Row("c.png", 300, State.STOPPED),
        Row("d.png", 300),
    ]
    t = runner.totals()
    assert t == Totals(files=2, before=1500, after=1000, dry_run=True, finished=3, total=4)
    assert t.saved == 500 and t.share == pytest.approx(100 / 3)
    assert runner.summary() == "2 files: 1.5k → 1.0k, would save 500b (33.3%) · 1 waiting"
    runner.rows[1].dry_run = False
    assert not runner.totals().dry_run


@pytest.mark.parametrize(("n", "text"), [
    (0, "0b"), (999, "999b"), (1000, "1.0k"), (91_300, "91.3k"), (123_456, "123k"),
    (4_200_000, "4.2m"), (5 * 10**15, "5000t"),
])
def test_size_text(n, text):
    assert size_text(n) == text


def test_presets(config_home):
    (config_home / "imgopt" / "config.toml").write_text(
        'quality = 70\n[preset.web]\nlossy = true\nbest = "all"\nexclude = "jxl"\nreplace = true\n')
    assert presets() == ["web"]
    assert preset_values(None) == {"lossy": False, "quality": 70, "max": False, "keep_meta": False,
                                   "best": [], "also": [], "replace": False, "min_saving": 0.0,
                                   "keep_dates": False, "jobs": None}
    web = preset_values("web")
    assert web["lossy"] and web["replace"] and "jxl" not in web["best"] and "avif" in web["best"]
    with pytest.raises(ValueError, match="unknown preset"):
        preset_values("nope")


def test_run_options(config_home):
    controls = {"lossy": True, "best": [], "replace": True}
    assert run_options(None, controls, False) == {"lossy": True, "best": [], "replace": False,
                                                  "exclude": [], "dry_run": False}
    (config_home / "imgopt" / "config.toml").write_text("[preset.web]\nlossy = true\n")
    options = run_options("web", {"best": ["jxl"]}, True)
    assert options["preset"] == "web" and options["dry_run"]
    assert options["config"] == config_home / "imgopt" / "config.toml"
    assert options["exclude"] == []                    # the controls' best is final


def test_preset_perception_quality(config_home):
    (config_home / "imgopt" / "config.toml").write_text("[preset.web]\nperception-quality = 70\n")
    assert preset_values("web")["perception_quality"] == 70
    assert "perception_quality" not in preset_values(None)   # off: left out


def test_run_options_perception_quality_off(config_home):
    """The window sends None for encoder quality mode: it must override a
    preset's -Q, so it becomes "off"."""
    assert run_options(None, {"perception_quality": None}, False)["perception_quality"] == "off"
    assert run_options(None, {"perception_quality": 80}, False)["perception_quality"] == 80


def test_perception_quality_off_overrides_preset(stubs, images, config_home, runner):
    (config_home / "imgopt" / "config.toml").write_text("[preset.web]\nperception-quality = 70\n")
    runner.submit([str(images / "a.png")], run_options("web", {"perception_quality": None}, False))
    (row,) = done(runner)
    assert row.state is State.DONE and row.result.note == ""
    assert runner.poll()[1] == []                      # no complaint about a missing scorer
    assert not stubs.calls("pngquant")                 # not lossy either: -Q implied it
