# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

import io
import os
import threading

import mozjpeg_lossless_optimization as mozjpeg
import pytest
from conftest import jpeg
from PIL import Image

from imgopt.files import Placed, place_new, replace_file
from imgopt.pipeline import process, process_all
from imgopt.report import Result, Status, Summary
from imgopt.settings import Settings


def args_of(stubs, tool):
    return [a for call in stubs.calls(tool) for a in call[1:]]


def test_lossless_in_place(stubs, images, capsys):
    link = images / "hardlink.png"
    os.link(images / "a.png", link)
    (images / "a.png").chmod(0o600)
    rc, out, _ = stubs.run(str(images / "a.png"), capsys=capsys)
    assert rc == 0
    assert (images / "a.png").stat().st_size == 900
    assert (images / "a.png").stat().st_mode & 0o777 == 0o600   # permissions kept
    assert link.stat().st_size == 1000                 # replaced by rename: the link keeps the old file
    assert not list(images.glob("*.imgopt-tmp"))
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


def test_progress_steps(stubs, images):
    seen = []
    s = Settings(best=("avif", "webp"), also=("jxl",))
    list(process_all([str(images / "a.png")], s, 1, lambda name, what: seen.append(what)))
    assert seen == ["optimizing", "trying avif", "trying webp", "copy jxl", None]


def test_status_line():
    out = io.StringIO()
    status = Status(out)
    status.update("dir/a.png", "optimizing")
    status.update("b.jpg", "trying avif")
    assert out.getvalue().endswith("a.png: optimizing  b.jpg: trying avif\033[0m")
    out.seek(0), out.truncate()
    with status.suspended():
        out.write("result\n")
    assert out.getvalue().startswith("\r\033[K" + "result\n")   # cleared first, then redrawn
    status.update("dir/a.png", None)
    status.update("b.jpg", None)
    assert out.getvalue().endswith("\r\033[K")                 # nothing left to show
    status.update("x" * 200 + ".png", "optimizing")
    assert out.getvalue().endswith("x…\033[0m")                # cut to the width (80)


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


def test_best_max_tries_jpeg_pixels(stubs, images, capsys):
    stubs.ratio("jpegtran", "1.0")       # keep the JPEG valid for decoding
    stubs.ratio("oxipng", "1.0")
    for tool in ("avifenc", "cwebp", "cjxl"):
        stubs.ratio(tool, "fail")
    rc, out, _ = stubs.run("-m", "-b", "avif,webp,jxl,png", str(images / "b.jpg"), capsys=capsys)
    assert rc == 0
    assert "--lossless" in args_of(stubs, "avifenc")
    assert "-lossless" in args_of(stubs, "cwebp")
    assert "[jpg -> png: b.png]" in out
    with Image.open(images / "b.jpg") as a, Image.open(images / "b.png") as b:
        assert a.convert("RGB").tobytes() == b.convert("RGB").tobytes()


def test_best_png_applies_orientation(stubs, tmp_path, capsys):
    buf, exif = io.BytesIO(), Image.Exif()
    exif[0x0112] = 6                     # rotate 90° clockwise
    Image.new("RGB", (32, 16), (10, 200, 10)).save(buf, "JPEG", exif=exif)
    (tmp_path / "r.jpg").write_bytes(buf.getvalue())
    stubs.ratio("jpegtran", "1.0")
    stubs.ratio("oxipng", "1.0")
    for tool in ("avifenc", "cwebp", "cjxl"):
        stubs.ratio(tool, "fail")
    stubs.run("-b", "png", str(tmp_path / "r.jpg"), capsys=capsys)
    with Image.open(tmp_path / "r.png") as im:
        assert im.size == (16, 32)
        assert 0x0112 not in im.getexif()


def test_best_without_max_skips_jpeg_pixels(stubs, images, capsys):
    stubs.ratio("jpegtran", "1.0")
    stubs.run("-b", "avif,webp", str(images / "b.jpg"), capsys=capsys)
    assert not stubs.calls("avifenc") and not stubs.calls("cwebp")


def test_also_max_stays_lossy_for_jpeg(stubs, images, capsys):
    stubs.run("-m", "-a", "webp", str(images / "b.jpg"), capsys=capsys)
    assert "-lossless" not in args_of(stubs, "cwebp")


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
    assert (images / "a.png").stat().st_size == 1000


def test_replace_file_failure_keeps_original(tmp_path, monkeypatch):
    src, dest = tmp_path / "new", tmp_path / "a.png"
    src.write_bytes(b"new")
    dest.write_bytes(b"original")

    def fail(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fail)
    assert not replace_file(src, dest)
    assert dest.read_bytes() == b"original"
    assert not list(tmp_path.glob("*.imgopt-tmp"))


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


def _flat(path, alpha=255):
    im = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
    im.paste((30, 90, 200, alpha), (5, 5, 30, 25))
    im.save(path)
    return im


def _encode(stubs, src, fmt, lossy=False):
    from imgopt.convert import encode
    for tool in ("oxipng", "gifsicle", "jpegtran", "pngquant"):
        stubs.ratio(tool, "1.0")             # the stubs' truncation would break the files
    out = src.with_name(f"out.{fmt}")
    ok = encode(src, src.suffix[1:], fmt, out, Settings(lossy=lossy), lossy=lossy, keep=False)
    return out if ok else None


def test_png_to_gif_lossless(stubs, tmp_path):
    im = _flat(tmp_path / "a.png")
    out = _encode(stubs, tmp_path / "a.png", "gif")
    with Image.open(out) as gif:
        assert gif.convert("RGBA").tobytes() == im.tobytes()


def test_png_to_gif_partial_alpha_needs_lossy(stubs, tmp_path):
    _flat(tmp_path / "a.png", alpha=100)
    assert _encode(stubs, tmp_path / "a.png", "gif") is None
    out = _encode(stubs, tmp_path / "a.png", "gif", lossy=True)
    with Image.open(out) as gif:
        assert gif.convert("RGBA").getpixel((10, 10))[3] == 0      # alpha 100 -> transparent


def test_png_to_jpg_lossy_and_opaque_only(stubs, tmp_path):
    Image.new("RGB", (40, 30), (200, 10, 10)).save(tmp_path / "o.png")
    assert _encode(stubs, tmp_path / "o.png", "jpg") is None
    with Image.open(_encode(stubs, tmp_path / "o.png", "jpg", lossy=True)) as jpg:
        assert jpg.format == "JPEG"
    _flat(tmp_path / "t.png")
    assert _encode(stubs, tmp_path / "t.png", "jpg", lossy=True) is None


def test_animated_gif_to_apng(stubs, tmp_path):
    frames = [Image.new("RGB", (20, 10), c) for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255))]
    frames[0].save(tmp_path / "a.gif", save_all=True, append_images=frames[1:], duration=100, loop=0)
    with Image.open(_encode(stubs, tmp_path / "a.gif", "png")) as png:
        assert png.n_frames == 3


def test_best_all_skips_own_format(stubs, images, capsys):
    seen = []
    list(process_all([str(images / "a.png")], Settings(best=("png", "webp")), 1,
                     lambda name, what: seen.append(what)))
    assert seen == ["optimizing", "trying webp", None]
