# Copyright (c) 2026 Martin J. Laubach
# SPDX-License-Identifier: BSD-3-Clause

"""-Q, --perception-quality: the search, its fallbacks, the options, and the
pipeline with stand-in tools and a fake scorer."""

import re
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

import imgopt
from imgopt import perceptual
from imgopt.config import Config, resolve
from imgopt.perceptual import MAX_PROBES, Probe, Reference, search
from imgopt.settings import Settings


def probe_with(score, size=lambda q: 100):
    """A search probe scoring SCORE(q), recording the qualities probed."""
    seen = []

    def probe(q):
        seen.append(q)
        return Probe(q, Path(f"q{q}"), size(q), score(q))
    return probe, seen


def test_search_finds_lowest_passing():
    probe, seen = probe_with(lambda q: q)
    found = search(57, probe)
    assert found is not None and found.q == 57
    assert seen == [50, 100, 57]   # interpolated between 50 and 100, close enough: done


def test_search_unreachable():
    probe, seen = probe_with(lambda q: q / 2)
    assert search(80, probe) is None
    assert seen == [50, 100]   # q 100 misses too: no use probing between


def test_search_all_pass():
    probe, _ = probe_with(lambda q: 100)
    assert search(80, probe).q == 0


def test_search_not_monotonic():
    # q 50 scores high by a fluke, everything below 50 misses: still a
    # result, the one passing probe
    probe, _ = probe_with(lambda q: 90 if q == 50 else min(q, 49))
    assert search(60, probe).q == 50


def test_search_smallest_file_wins():
    # passes from q 60 up, but q 100 makes the smallest file
    probe, seen = probe_with(lambda q: q, size=lambda q: 50 if q == 100 else 100)
    found = search(60, probe)
    assert 60 in seen and found.q == 100


def test_search_flat_curve_bisects():
    # flat up to 99, lossless at 100: interpolating towards 100 would creep
    # up a few q per probe and end at q 100; first passing is q 84
    probe, seen = probe_with(lambda q: 100 if q == 100 else 70 + 0.06 * q)
    found = search(75, probe)
    assert found is not None and 84 <= found.q < 100 and len(seen) <= MAX_PROBES


def test_search_undecodable_is_a_miss():
    probe, _ = probe_with(lambda q: None if q < 90 else 95)
    assert search(80, probe).q == 90


@pytest.fixture
def scorer(monkeypatch):
    """A fake imgopt.ssimulacra2 whose score is SCORE(q), q read from the
    probe's folder name (perceptual.encode makes NAME.qN/); decoding is
    skipped. Returns the list of scored qualities; set scorer.score."""
    scored = []
    module = types.ModuleType("imgopt.ssimulacra2")

    def score(reference, distorted):
        q = int(re.search(r"\.q(\d+)/", str(distorted)).group(1))
        scored.append(q)
        return fake.score(q)

    module.score = score
    module.prepare = lambda reference: lambda distorted: score(reference, distorted)
    fake = types.SimpleNamespace(score=lambda q: q + 10.0, scored=scored)
    monkeypatch.setitem(sys.modules, "imgopt.ssimulacra2", module)
    monkeypatch.setattr(perceptual, "_decode", lambda path, oriented: path)
    return fake


def still(path: Path, size: int = 16) -> Path:
    im = Image.new("RGB", (size, size), (200, 50, 50))
    im.save(path)
    return path


def animated(path: Path) -> Path:
    frames = [Image.new("RGB", (16, 16), c) for c in ((255, 0, 0), (0, 0, 255))]
    frames[0].save(path, save_all=True, append_images=frames[1:])
    return path


def write_q(s: Settings, path: Path) -> bool:
    path.write_bytes(b"x" * (s.quality + 1))
    return True


def test_encode(scorer, tmp_path):
    out = tmp_path / "c.webp"
    ok, note = perceptual.encode(write_q, out, Settings(perception_quality=80), Reference(still(tmp_path / "s.png")),
                                 oriented=True)
    assert ok and note == "q70 ≈80.0"
    assert out.stat().st_size == 71


def test_encode_identical_is_lossless(scorer, tmp_path):
    scorer.score = lambda q: 100 if q >= 60 else 50
    ok, note = perceptual.encode(write_q, tmp_path / "c.png", Settings(perception_quality=80),
                                 Reference(still(tmp_path / "s.png")), oriented=False)
    assert ok and note == "lossless"


def test_encode_unreachable(scorer, tmp_path):
    scorer.score = lambda q: 50
    out = tmp_path / "c.webp"
    ok, note = perceptual.encode(write_q, out, Settings(perception_quality=80), Reference(still(tmp_path / "s.png")),
                                 oriented=True)
    assert (ok, note) == (False, "-Q 80 not reached")
    assert not out.exists()


def test_encode_fails_once(scorer, tmp_path):
    calls = []
    ok, note = perceptual.encode(lambda s, path: calls.append(s) and False, tmp_path / "c.jpg",
                                 Settings(perception_quality=80), Reference(still(tmp_path / "s.png")), oriented=True)
    assert (ok, note) == (False, "")
    assert len(calls) == 1   # it would fail at any quality


@pytest.mark.parametrize(("source", "note"), [
    (lambda d: animated(d / "s.gif"), "q75, not scored: animated"),
    (lambda d: d / "missing.png", "q75, not scored: can't decode"),
])
def test_encode_unscored_uses_q(scorer, tmp_path, source, note):
    out = tmp_path / "c.webp"
    s = Settings(quality=75, perception_quality=80)
    assert perceptual.encode(write_q, out, s, Reference(source(tmp_path)), oriented=True) == (True, note)
    assert out.stat().st_size == 76 and not scorer.scored


def test_encode_scorer_refuses_uses_q(scorer, tmp_path):
    def refuse(q):
        raise ValueError("image too small")
    scorer.score = refuse
    out = tmp_path / "c.webp"
    s = Settings(quality=75, perception_quality=80)
    assert perceptual.encode(write_q, out, s, Reference(still(tmp_path / "s.png", 4)), oriented=True) == (
        True, "q75, not scored")
    assert out.stat().st_size == 76


def test_reference_orientation(tmp_path):
    im = Image.new("RGB", (32, 16))
    exif = Image.Exif()
    exif[0x0112] = 6
    im.save(tmp_path / "r.jpg", exif=exif)
    ref = Reference(tmp_path / "r.jpg")
    assert ref.image(oriented=False).size == (32, 16)
    assert ref.image(oriented=True).size == (16, 32)


def test_reference_shared_unless_turned(tmp_path):
    """Unturned, the in-place and conversion searches share one image (and
    so one prepared scorer): its cache is large."""
    ref = Reference(still(tmp_path / "s.png"))
    assert ref.image(oriented=False) is ref.image(oriented=True)
    im = Image.new("RGB", (32, 16))
    exif = Image.Exif()
    exif[0x0112] = 6
    im.save(tmp_path / "r.jpg", exif=exif)
    ref = Reference(tmp_path / "r.jpg")
    assert ref.image(oriented=False) is not ref.image(oriented=True)


# options and config


def settings(*cli: str, config: str = "") -> Settings:
    from imgopt.cli import _given, build_parser
    from imgopt.config import validate

    cfg = Config(Path("x.toml"), defaults=validate(_toml(config), "x") if config else {})
    return resolve(cfg, None, _given(build_parser().parse_args(list(cli)))).settings()


def _toml(text: str) -> dict:
    import tomllib
    return tomllib.loads(text)


def test_options():
    assert settings() == Settings()                       # off by default, nothing else changes
    s = settings("-Q", "80")
    assert s.perception_quality == 80 and s.lossy         # implies -l
    assert settings("--perception-quality=95", "--no-lossy").lossy
    assert settings("-Q", "80", "-Q", "off") == Settings()
    assert settings("--no-perception-quality", config="perception-quality = 70") == Settings()
    assert settings("-Q", "off", config="perception-quality = 70") == Settings()
    assert settings(config='perception-quality = "off"') == Settings()
    assert settings(config="perception-quality = 70").perception_quality == 70


@pytest.mark.parametrize("value", ["29", "96", "high", "80.5"])
def test_option_errors(value, capsys):
    from imgopt.cli import main
    with pytest.raises(SystemExit) as e:
        main(["-Q", value, "x"])
    assert e.value.code == 2
    assert "perception-quality must be 30-95" in capsys.readouterr().err


@pytest.mark.parametrize(("text", "message"), [
    ("perception-quality = 20", "perception-quality must be 30-95"),
    ('perception-quality = "high"', "perception-quality: must be a number"),
    ("perception-quality = true", "perception-quality: must be a number"),
    ('quality = "off"', "quality: must be a number"),   # "off" only for -Q
])
def test_config_errors(config_home, capsys, text, message):
    from imgopt.cli import main
    (config_home / "imgopt" / "config.toml").write_text(text)
    assert main(["--show-config"]) == 2
    assert message in capsys.readouterr().err


def test_show_config(config_home, capsys, tmp_path):
    import tomllib

    from imgopt.cli import main
    (config_home / "imgopt" / "config.toml").write_text("perception-quality = 70\n")
    assert main(["--show-config"]) == 0
    shown = capsys.readouterr().out
    assert "perception-quality = 70  # config" in shown
    assert tomllib.loads(shown)["lossy"] is False         # as set; implied only in the settings
    assert main(["-Q", "off", "--show-config"]) == 0
    assert "perception-quality" not in capsys.readouterr().out


# the pipeline, with the stand-in tools


def test_in_place(stubs, scorer, tmp_path, capsys):
    f = still(tmp_path / "a.png")
    rc, out, err = stubs.run("-Q", "80", str(f), capsys=capsys)
    assert rc == 0, err
    assert "a.png  [q70 ≈80.0]" in out
    qualities = [a for c in stubs.calls("pngquant") for a in c if a.startswith("--quality=")]
    assert len(qualities) == len(scorer.scored) <= MAX_PROBES and "--quality=50-70" in qualities


def test_in_place_max_once(stubs, scorer, tmp_path, capsys):
    f = still(tmp_path / "a.png")
    rc, out, err = stubs.run("-m", "-Q", "80", str(f), capsys=capsys)
    assert rc == 0, err
    assert "a.png  [q70 ≈80.0]" in out
    efforts = [c[c.index("-o") + 1] for c in stubs.calls("oxipng")]
    # the probes without --max, then one full-effort lossless pass on the result
    assert efforts == ["4"] * len(scorer.scored) + ["max"]
    assert len(stubs.calls("pngquant")) == len(scorer.scored)


def test_in_place_unreachable_is_lossless(stubs, scorer, tmp_path, capsys):
    scorer.score = lambda q: 50
    f = still(tmp_path / "a.png")
    size = f.stat().st_size
    rc, out, _ = stubs.run("-Q", "80", str(f), capsys=capsys)
    assert rc == 0
    assert "[-Q 80 not reached]" in out
    assert len(stubs.calls("pngquant")) == 2   # q 50 and 100
    assert len(stubs.calls("oxipng")) == 3     # the probes', then lossless alone
    assert f.stat().st_size == int(size * 0.9)


def test_animated_uses_q(stubs, scorer, tmp_path, capsys):
    f = animated(tmp_path / "a.gif")
    rc, out, _ = stubs.run("-Q", "80", "-q", "60", str(f), capsys=capsys)
    assert rc == 0
    assert "[q60, not scored: animated]" in out
    assert [c for c in stubs.calls("gifsicle") if "--lossy=80" in c]
    assert not scorer.scored


def test_conversion(stubs, scorer, tmp_path, capsys):
    stubs.ratio("cwebp", "0.5")
    f = still(tmp_path / "a.png")
    rc, out, err = stubs.run("-Q", "80", "-b", "webp", "-a", "avif", str(f), capsys=capsys)
    assert rc == 0, err
    assert "[png -> webp: a.webp, q70 ≈80.0]" in out
    assert (tmp_path / "a.webp").exists() and (tmp_path / "a.avif").exists()
    assert ["-q", "70"] in [c[c.index("-q"):c.index("-q") + 2] for c in stubs.calls("cwebp")]
    assert ["-q", "70"] in [c[c.index("-q"):c.index("-q") + 2] for c in stubs.calls("avifenc")]


def test_conversion_unreachable_is_no_candidate(stubs, scorer, tmp_path, capsys):
    stubs.ratio("cwebp", "0.5")
    scorer.score = lambda q: 50
    f = still(tmp_path / "a.png")
    rc, out, _ = stubs.run("-Q", "80", "-b", "webp", str(f), capsys=capsys)
    assert rc == 0
    assert not (tmp_path / "a.webp").exists()
    assert "[-Q 80 not reached]" in out


def test_without_q_no_search(stubs, images, monkeypatch, capsys):
    def never(*args, **kwargs):
        raise AssertionError("searched without -Q")
    monkeypatch.setattr(perceptual, "encode", never)
    monkeypatch.setattr(perceptual, "_prepare", never)
    rc, out, err = stubs.run("-l", "-b", "all", "-a", "avif", str(images), capsys=capsys)
    assert rc == 0 and not err
    assert "≈" not in out


def test_no_scorer(stubs, images, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "imgopt.ssimulacra2", None)   # import fails
    rc, _, err = stubs.run("-Q", "80", str(images), capsys=capsys)
    assert rc == 2 and "SSIMULACRA2 scoring can't be loaded" in err
    assert not stubs.calls()
    with pytest.raises(ValueError, match="SSIMULACRA2"):
        imgopt.optimize_all([str(images)], perception_quality=80)


def test_jxl_needs_djxl(stubs, scorer, images, capsys):
    rc, _, err = stubs.run("-Q", "80", "-b", "all", str(images), capsys=capsys)
    assert rc == 2 and "needs djxl" in err
    rc, _, err = stubs.run("-Q", "80", "-b", "all", "-x", "jxl", str(images), capsys=capsys)
    assert rc == 0, err


def test_api(stubs, scorer, tmp_path):
    f = still(tmp_path / "a.png")
    assert imgopt.optimize(f, perception_quality=80).note == "[q70 ≈80.0]"
    still(f)
    assert imgopt.optimize(f, perception_quality="off").note == ""
