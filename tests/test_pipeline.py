import os
import threading

import mozjpeg_lossless_optimization as mozjpeg
import pytest
from conftest import jpeg
from PIL import Image

from imgopt.files import Placed, place_new
from imgopt.pipeline import process
from imgopt.report import Result, Summary
from imgopt.settings import Settings


def args_of(stubs, tool):
    return [a for call in stubs.calls(tool) for a in call[1:]]


def test_lossless_in_place(stubs, images, capsys):
    link = images / "hardlink.png"
    os.link(images / "a.png", link)
    inode = (images / "a.png").stat().st_ino
    rc, out, _ = stubs.run(str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert (images / "a.png").stat().st_size == 900
    assert (images / "a.png").stat().st_ino == inode
    assert link.stat().st_size == 900                  # hard link kept
    assert "--strip" in args_of(stubs, "oxipng")
    assert not stubs.calls("pngquant")                 # lossless: no pngquant
    assert "1 files, 1000 -> 900 bytes, saved 100 bytes (10.0%)" in out


def test_all_formats(stubs, images, capsys):
    rc, out, _ = stubs.run(str(images), capsys=capsys)
    assert rc == 0
    assert "4 files" in out
    assert {c[0] for c in stubs.calls()} == {"oxipng", "jpegtran", "gifsicle", "svgo"}


def test_keep_meta(stubs, images, capsys):
    stubs.run("-k", str(images), capsys=capsys)
    assert "--strip" not in args_of(stubs, "oxipng")
    assert ["-copy", "all"] == args_of(stubs, "jpegtran")[:2]
    assert "--no-comments" not in args_of(stubs, "gifsicle")


def test_rotated_jpeg_keeps_only_orientation(stubs, tmp_path, capsys):
    (tmp_path / "r.jpg").write_bytes(jpeg(6, make=b"PhoneCam", size=2000))
    stubs.ratio("jpegtran", "1.0")       # no gain: the stubs' truncation would cut the headers
    rc, _, _ = stubs.run(str(tmp_path / "r.jpg"), capsys=capsys)
    assert rc == 0
    assert [call[2] for call in stubs.calls("jpegtran")] == ["icc", "icc"]   # stripped
    with Image.open(tmp_path / "r.jpg") as im:
        assert dict(im.getexif()) == {0x0112: 6}   # ...but the orientation is back


def test_rotated_jpeg_conversions_keep_orientation(stubs, tmp_path, capsys):
    (tmp_path / "r.jpg").write_bytes(jpeg(6, make=b"PhoneCam", size=2000))
    stubs.ratio("jpegtran", "1.0")
    stubs.ratio("jpegoptim", "1.0")
    stubs.ratio("cjxl", "0.5")
    stubs.ratio("avifenc", "0.5")
    stubs.run("-l", "-b", "avif,jxl", str(tmp_path / "r.jpg"), capsys=capsys)
    avif, = stubs.calls("avifenc")
    cjxl, = stubs.calls("cjxl")
    assert "--ignore-exif" not in avif and "strip=exif" not in cjxl
    source = cjxl[-2]                        # lossy: a stripped copy of the original
    assert source.endswith("stripped.jpg")


def test_orientation_fallback_keeps_all_metadata(stubs, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("imgopt.pipeline.set_orientation", lambda path, o: False)
    (tmp_path / "r.jpg").write_bytes(jpeg(6, size=2000))
    stubs.ratio("jpegtran", "1.0")
    stubs.run(str(tmp_path / "r.jpg"), capsys=capsys)
    assert [call[2] for call in stubs.calls("jpegtran")] == ["icc", "icc", "all", "all"]


def test_keep_dates(stubs, images, capsys):
    old = 1_600_000_000
    for p in images.iterdir():
        os.utime(p, (old, old))
    stubs.ratio("cwebp", "0.5")
    rc, _, _ = stubs.run("-d", "-l", "-b", "webp", str(images / "a.png"), str(images / "b.jpg"),
                         capsys=capsys)
    assert rc == 0
    for name in ("a.png", "a.webp", "b.jpg", "b.webp"):
        assert (images / name).stat().st_mtime == old, name


def test_dates_change_by_default(stubs, images, capsys):
    os.utime(images / "a.png", (1_600_000_000, 1_600_000_000))
    stubs.run(str(images / "a.png"), capsys=capsys)
    assert (images / "a.png").stat().st_mtime > 1_600_000_000


def test_progress_counter(capsys):
    summary = Summary(dry_run=False, total=12, progress=True)
    summary.complete(None)
    summary.complete(Result("x.png", 100, 50))
    assert capsys.readouterr().out.startswith("[ 2/12]   50.0%")


@pytest.mark.parametrize(("argv", "markers"), [([], "ICC"), (["-k"], "ALL")])
def test_mozjpeg_candidate(stubs, images, capsys, monkeypatch, argv, markers):
    seen = []

    def fake_optimize(data, copy):
        seen.append(copy.name)
        return data[:500]

    monkeypatch.setattr(mozjpeg, "optimize", fake_optimize)
    stubs.run(*argv, str(images / "b.jpg"), capsys=capsys)
    assert seen == [markers]
    assert (images / "b.jpg").stat().st_size == 500     # beat jpegtran's 810


def test_lossy(stubs, images, capsys):
    stubs.run("-l", "-q", "70", str(images), capsys=capsys)
    assert "--quality=50-70" in args_of(stubs, "pngquant")
    assert "--max=70" in args_of(stubs, "jpegoptim")
    assert "--lossy=60" in args_of(stubs, "gifsicle")


def test_min_saving(stubs, images, capsys):
    rc, out, _ = stubs.run("-s", "20", str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert (images / "a.png").stat().st_size == 1000
    assert "(only 10.0% < 20%, untouched)" in out


def test_dry_run(stubs, images, capsys):
    rc, out, _ = stubs.run("-n", "-b", "all", str(images), capsys=capsys)
    assert rc == 0
    assert sorted(p.name for p in images.iterdir()) == ["a.png", "b.jpg", "c.gif", "d.svg"]
    assert all(p.stat().st_size == 1000 for p in images.iterdir())
    assert "would save" in out and "would be kept" in out


def test_tool_failure_leaves_file(stubs, images, capsys):
    stubs.ratio("oxipng", "fail")
    rc, out, _ = stubs.run(str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert (images / "a.png").stat().st_size == 1000
    assert "--" in out


def test_missing_tool(stubs, images, capsys):
    stubs.remove("svgo")
    rc, _, err = stubs.run(str(images / "d.svg"), capsys=capsys)
    assert rc == 0
    assert "svgo not found" in err
    assert (images / "d.svg").stat().st_size == 1000


def test_best_writes_winner_next_to_original(stubs, images, capsys):
    stubs.ratio("cjxl", "0.5")
    rc, out, _ = stubs.run("-b", "all", str(images / "b.jpg"), capsys=capsys)
    assert rc == 0
    # jpegtran runs twice (progressive, baseline): 1000 -> 900 -> 810
    assert (images / "b.jpg").stat().st_size == 810
    assert (images / "b.jxl").stat().st_size == 405      # from the optimized copy
    assert "[jpg -> jxl: b.jxl], original 19.0% smaller in place" in out
    assert "1 originals (810 bytes) are kept" in out
    assert "--lossless_jpeg=1" in args_of(stubs, "cjxl")
    assert not stubs.calls("avifenc")                    # JPEG -> AVIF needs -l


def test_best_lossy_strips_jxl_metadata(stubs, images, capsys):
    stubs.run("-l", "-b", "jxl", str(images / "b.jpg"), capsys=capsys)
    call = stubs.calls("cjxl")[0]
    assert "strip=exif" in call and call[-2] == str(images / "b.jpg")   # from the original


def test_best_never_overwrites(stubs, images, capsys):
    (images / "a.webp").write_bytes(b"mine")
    rc, _, err = stubs.run("-b", "webp", str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert (images / "a.webp").read_bytes() == b"mine"
    assert "a.webp exists, not overwriting" in err


def test_replace_trashes_untouched_original(stubs, images, capsys):
    original = (images / "a.png").read_bytes()
    stubs.ratio("cwebp", "0.5")
    rc, out, _ = stubs.run("-l", "-b", "webp", "--replace", str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert not (images / "a.png").exists()
    assert (images / "a.webp").exists()
    assert (images.parent / "Trash/a.png").read_bytes() == original
    assert "kept" not in out


def test_also(stubs, images, capsys):
    (images / "b.webp").write_bytes(b"mine")
    rc, _, _ = stubs.run("-a", "webp,avif", str(images / "b.jpg"), capsys=capsys)
    assert rc == 0
    assert (images / "b.webp").read_bytes() == b"mine"
    assert (images / "b.avif").exists()                  # lossy fallback for JPEG -> AVIF


def test_write_failure(stubs, images, capsys):
    (images / "a.png").chmod(0o444)
    rc, _, err = stubs.run(str(images / "a.png"), capsys=capsys)
    assert rc == 1
    assert "failed to write" in err


def test_missing_path(stubs, tmp_path, capsys):
    rc, out, err = stubs.run(str(tmp_path / "nope"), capsys=capsys)
    assert rc == 1
    assert "no such file or directory" in err
    assert "no images found" in out


def test_skipped_paths(stubs, images, capsys):
    for d in (".git", "node_modules", ".Trash"):
        (images / d).mkdir()
        (images / d / "x.png").write_bytes(b"x" * 100)
    (images / "link.png").symlink_to(images / "a.png")
    (images / "x.png.imgopt-tmp").write_bytes(b"x" * 100)
    (images / "notes.txt").write_bytes(b"x" * 100)
    (images / "empty.png").write_bytes(b"")
    (images / "UPPER.JPEG").write_bytes(jpeg())
    _, out, _ = stubs.run(str(images), capsys=capsys)
    assert "5 files" in out
    assert "UPPER.JPEG" in out


def test_same_file_twice(stubs, images, capsys):
    os.link(images / "a.png", images / "hardlink.png")
    rc, out, _ = stubs.run(str(images), str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert "4 files" in out
    assert len(stubs.calls("oxipng")) == 1


def test_leading_dash_path(stubs, images, capsys, monkeypatch):
    monkeypatch.chdir(images)
    os.rename("a.png", "-a.png")
    stubs.ratio("cwebp", "0.5")
    rc, out, _ = stubs.run("-l", "-b", "webp", "--", "-a.png", capsys=capsys)
    assert rc == 0
    assert "./-a.png" in args_of(stubs, "cwebp")        # lossy conversion reads the original
    assert (images / "-a.webp").exists()
    assert "-a.png  [png -> webp" in out


def test_cancelled_job_does_nothing(stubs, images):
    cancel = threading.Event()
    cancel.set()
    assert process(str(images / "a.png"), Settings(), cancel) is None
    assert (images / "a.png").stat().st_size == 1000


def test_place_new_race(tmp_path):
    src = tmp_path / "src"
    src.write_bytes(b"x" * 10000)
    target = tmp_path / "t.avif"
    results = []
    threads = [threading.Thread(target=lambda: results.append(place_new(src, target))) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(Placed.OK) == 1
    assert results.count(Placed.EXISTS) == 15
    assert target.read_bytes() == src.read_bytes()


@pytest.mark.parametrize("ratio", ["1.0", "0.0"])
def test_no_gain_or_empty_output_ignored(stubs, images, capsys, ratio):
    stubs.ratio("oxipng", ratio)
    stubs.run(str(images / "a.png"), capsys=capsys)
    assert (images / "a.png").stat().st_size == 1000
