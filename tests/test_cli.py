"""CLI integration tests (click CliRunner, native tmp_path)."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from geosorter.cli import cli

FIXTURES = Path(__file__).parent / "fixtures" / "geonames"
MEDIA = Path(__file__).parent / "fixtures" / "media"


def _write_cfg(tmp_path: Path) -> Path:
    cfg = tmp_path / "geosorter.toml"
    # single-quoted TOML literal strings — no escaping of Windows backslashes.
    cfg.write_text(
        f"index_db_path = '{tmp_path / 'index.db'}'\n"
        f"geonames_db_path = '{tmp_path / 'geonames.db'}'\n"
        "spatial_index = 'rtree'\n",
        encoding="utf-8",
    )
    return cfg


def test_help_lists_commands():
    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    for cmd in ("init-config", "bootstrap", "version", "extract-test"):
        assert cmd in result.output


def test_extract_test_outputs_json():
    result = CliRunner().invoke(cli, ["extract-test", str(MEDIA / "dji_photo.jpg")])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["media_type"] == "photo"
    assert data["gps_source"] == "exif"
    assert data["codec"] is None
    assert data["lat"] == pytest.approx(43.0148385)


def test_init_config_writes_and_refuses_overwrite(tmp_path):
    runner = CliRunner()
    cfg = tmp_path / "starter.toml"
    r1 = runner.invoke(cli, ["init-config", "--config", str(cfg)])
    assert r1.exit_code == 0, r1.output
    assert cfg.exists()

    r2 = runner.invoke(cli, ["init-config", "--config", str(cfg)])
    assert r2.exit_code != 0  # refuses without --force

    r3 = runner.invoke(cli, ["init-config", "--config", str(cfg), "--force"])
    assert r3.exit_code == 0, r3.output


def test_bootstrap_from_fixtures_loads_db(tmp_path):
    cfg = _write_cfg(tmp_path)
    result = CliRunner().invoke(
        cli,
        ["bootstrap", "--from", str(FIXTURES), "--no-download", "--config", str(cfg)],
    )
    assert result.exit_code == 0, result.output
    assert "3 places" in result.output

    gn_db = tmp_path / "geonames.db"
    assert gn_db.exists()
    conn = sqlite3.connect(str(gn_db))
    try:
        assert conn.execute("SELECT COUNT(*) FROM geonames").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM geonames_rtree").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM country_info").fetchone()[0] == 2
    finally:
        conn.close()


def test_bootstrap_no_download_without_from_errors(tmp_path):
    cfg = _write_cfg(tmp_path)
    result = CliRunner().invoke(
        cli, ["bootstrap", "--no-download", "--config", str(cfg)]
    )
    assert result.exit_code != 0
    assert "--from" in result.output


def _write_cfg_organize(tmp_path: Path) -> tuple[Path, Path, Path]:

    from geosorter import geonames_loader

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    library = tmp_path / "library"
    gn_db = tmp_path / "geonames.db"
    geonames_loader.load(gn_db, FIXTURES, spatial_index="rtree")
    cfg = tmp_path / "geosorter.toml"
    cfg.write_text(
        f"inbox_path = '{inbox}'\n"
        f"library_root = '{library}'\n"
        f"index_db_path = '{tmp_path / 'index.db'}'\n"
        f"geonames_db_path = '{gn_db}'\n"
        "spatial_index = 'rtree'\n",
        encoding="utf-8",
    )
    return cfg, inbox, library


def test_help_lists_organize_verbs():
    result = CliRunner().invoke(cli, ["--help"])
    assert "organize" in result.output
    assert "verify-library" in result.output
    assert "rescan" in result.output
    assert "recover-collisions" in result.output
    assert "diagnose-inbox" in result.output
    assert "clear-derived-cache" in result.output


def test_clear_derived_cache_verb(tmp_path):
    # The verb wipes the cheap local kinds (posters/thumbs/previews/collage) and SPARES
    # the expensive proxies/stitch kinds (m-fix-stale-derived-cache-thumbnails).
    cache_dir = tmp_path / "derivedcache"
    cfg = tmp_path / "geosorter.toml"
    cfg.write_text(
        f"index_db_path = '{tmp_path / 'index.db'}'\n"
        f"geonames_db_path = '{tmp_path / 'geonames.db'}'\n"
        f"cache_dir = '{cache_dir}'\n"
        "spatial_index = 'rtree'\n",
        encoding="utf-8",
    )
    base = cache_dir / ".geosorter-cache"
    (base / "posters").mkdir(parents=True)
    (base / "proxies").mkdir(parents=True)
    (base / "posters" / "a.jpg").write_bytes(b"x")
    proxy = base / "proxies" / "p.mp4"
    proxy.write_bytes(b"y")

    result = CliRunner().invoke(cli, ["clear-derived-cache", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert "removed 1 file" in result.output
    assert not (base / "posters" / "a.jpg").exists()  # cheap kind wiped
    assert proxy.exists()  # expensive proxy spared


def test_diagnose_inbox_reports_duplicate_cli(tmp_path):
    # Organize a real DJI photo, then re-import the SAME bytes under a new name:
    # diagnose-inbox must flag the re-import as a duplicate (the silent stuck case).
    import shutil

    cfg, inbox, _library = _write_cfg_organize(tmp_path)
    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    CliRunner().invoke(cli, ["organize", "--yes", "--config", str(cfg)])
    # The first source was moved out; drop a same-content re-import back in.
    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0002.JPG")

    r = CliRunner().invoke(cli, ["diagnose-inbox", "--config", str(cfg)])
    assert r.exit_code == 0, r.output
    assert "duplicate" in r.output
    assert "DJI_0002.JPG" in r.output

    # --no-hash skips duplicate detection: the same file reads as would-organize.
    r2 = CliRunner().invoke(cli, ["diagnose-inbox", "--no-hash", "--config", str(cfg)])
    assert r2.exit_code == 0, r2.output
    assert "duplicates not detected" in r2.output


def test_recover_collisions_dry_run_no_collisions_cli(tmp_path):
    # On a clean organized library (no collisions) the verb runs and reports zero.
    cfg, inbox, _library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    CliRunner().invoke(cli, ["organize", "--yes", "--config", str(cfg)])
    r = CliRunner().invoke(cli, ["recover-collisions", "--dry-run", "--config", str(cfg)])
    assert r.exit_code == 0, r.output
    assert "collisions found:    0" in r.output


def test_organize_requires_inbox_and_library(tmp_path):
    cfg = _write_cfg(tmp_path)  # no inbox_path / library_root
    result = CliRunner().invoke(cli, ["organize", "--config", str(cfg)])
    assert result.exit_code != 0
    assert "inbox_path" in result.output and "library_root" in result.output


def test_organize_first_run_gate_declined(tmp_path):
    # Gate runs BEFORE extraction, so this needs no ExifTool.
    cfg, inbox, library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    result = CliRunner().invoke(cli, ["organize", "--config", str(cfg)], input="n\n")
    assert result.exit_code == 0, result.output
    assert "declined" in result.output.lower()
    assert (inbox / "DJI_0001.JPG").exists()  # nothing moved
    assert not library.exists() or not any(library.rglob("*"))


def test_organize_dry_run_real_photo(tmp_path):
    cfg, inbox, library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    result = CliRunner().invoke(cli, ["organize", "--dry-run", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert "DRY RUN" in result.output
    assert "organized:          1" in result.output
    assert (inbox / "DJI_0001.JPG").exists()  # dry-run moved nothing
    assert not library.exists() or not any(library.rglob("*"))


def test_organize_then_verify_library_cli(tmp_path):
    # Full destructive CLI organize (--yes) then verify-library on the result.
    cfg, inbox, library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    r1 = CliRunner().invoke(cli, ["organize", "--yes", "--config", str(cfg)])
    assert r1.exit_code == 0, r1.output
    assert "organized:          1" in r1.output
    assert not (inbox / "DJI_0001.JPG").exists()  # source auto-deleted

    r2 = CliRunner().invoke(cli, ["verify-library", "--config", str(cfg)])
    assert r2.exit_code == 0, r2.output
    assert "checked 1, ok 1" in r2.output


def test_undo_nothing_when_log_empty(tmp_path):
    cfg, _inbox, _library = _write_cfg_organize(tmp_path)
    result = CliRunner().invoke(cli, ["undo", "--yes", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert "Nothing to undo" in result.output


def test_organize_then_undo_cli(tmp_path):
    # Full destructive CLI organize (--yes) then undo (--yes) round-trips the file.
    cfg, inbox, library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    r1 = CliRunner().invoke(cli, ["organize", "--yes", "--config", str(cfg)])
    assert r1.exit_code == 0, r1.output
    assert not (inbox / "DJI_0001.JPG").exists()  # source auto-deleted

    r2 = CliRunner().invoke(cli, ["undo", "--yes", "--config", str(cfg)])
    assert r2.exit_code == 0, r2.output
    assert "restored:  1" in r2.output
    assert (inbox / "DJI_0001.JPG").exists()  # back in the inbox
    assert not any(p.is_file() for p in library.rglob("*"))  # library copy gone


def test_rescan_prunes_missing_cli(tmp_path):
    # Organize a photo, move it out of the library by hand, then rescan: the stale
    # index row is pruned so verify-library has nothing left to check.
    cfg, inbox, library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    r1 = CliRunner().invoke(cli, ["organize", "--yes", "--config", str(cfg)])
    assert r1.exit_code == 0, r1.output
    dest = next(p for p in library.rglob("*") if p.is_file())
    dest.unlink()  # capture moved out of the library

    r2 = CliRunner().invoke(cli, ["rescan", "--yes", "--config", str(cfg)])
    assert r2.exit_code == 0, r2.output
    assert "pruned: 1" in r2.output

    r3 = CliRunner().invoke(cli, ["verify-library", "--config", str(cfg)])
    assert r3.exit_code == 0, r3.output
    assert "checked 0" in r3.output  # the pruned row is gone


def test_rescan_dry_run_writes_nothing_cli(tmp_path):
    cfg, inbox, library = _write_cfg_organize(tmp_path)
    import shutil

    shutil.copy(MEDIA / "dji_photo.jpg", inbox / "DJI_0001.JPG")
    CliRunner().invoke(cli, ["organize", "--yes", "--config", str(cfg)])
    next(p for p in library.rglob("*") if p.is_file()).unlink()

    r1 = CliRunner().invoke(cli, ["rescan", "--dry-run", "--config", str(cfg)])
    assert r1.exit_code == 0, r1.output
    assert "dry run" in r1.output.lower()
    assert "would prune: 1" in r1.output

    # Nothing was written: a second dry-run still finds the same stale row.
    r2 = CliRunner().invoke(cli, ["rescan", "--dry-run", "--config", str(cfg)])
    assert "would prune: 1" in r2.output


def test_restitch_verb_renders_report(tmp_path, monkeypatch):
    from geosorter.restitch import RestitchReport

    cfg = _write_cfg(tmp_path)
    captured = {}

    def fake(cfg_obj, *, force_all, dry_run, progress=None):
        captured["force_all"] = force_all
        captured["dry_run"] = dry_run
        return RestitchReport(targets=2, restitched=1, projections={"flat": 1})

    monkeypatch.setattr("geosorter.cli.run_restitch", fake)
    result = CliRunner().invoke(cli, ["restitch", "--yes", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert captured == {"force_all": False, "dry_run": False}
    assert "Re-stitch complete." in result.output
    assert "restitched: 1" in result.output
    assert "flat: 1" in result.output


def test_restitch_all_dry_run_flags(tmp_path, monkeypatch):
    from geosorter.restitch import RestitchReport

    cfg = _write_cfg(tmp_path)
    captured = {}

    def fake(cfg_obj, *, force_all, dry_run, progress=None):
        captured["force_all"] = force_all
        captured["dry_run"] = dry_run
        return RestitchReport(targets=3, dry_run=True)

    monkeypatch.setattr("geosorter.cli.run_restitch", fake)
    # --dry-run skips the confirmation prompt entirely.
    result = CliRunner().invoke(cli, ["restitch", "--all", "--dry-run", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert captured == {"force_all": True, "dry_run": True}
    assert "3 panorama(s) would be re-stitched" in result.output


# --- warm-proxies verb (#117) ----------------------------------------------- #


def _warm_cfg(tmp_path: Path) -> Path:
    # Like _write_cfg but also sets library_root, which warm-proxies requires.
    cfg = tmp_path / "geosorter.toml"
    cfg.write_text(
        f"index_db_path = '{tmp_path / 'index.db'}'\n"
        f"geonames_db_path = '{tmp_path / 'geonames.db'}'\n"
        f"library_root = '{tmp_path / 'lib'}'\n"
        "spatial_index = 'rtree'\n",
        encoding="utf-8",
    )
    return cfg


def _fake_warm(captured):
    from geosorter.derived import EvictionResult
    from geosorter.warm import WarmResult

    def fake(cfg_obj, batch_id=None, **kwargs):
        captured["batch_id"] = batch_id
        captured["warm_proxies"] = cfg_obj.warm_proxies
        return WarmResult(
            batch_id=batch_id,
            warmed=3,
            eviction=EvictionResult(bytes_before=0, bytes_after=0, deleted=0, skipped=0),
            proxies_warmed=2,
        )

    return fake


def test_warm_proxies_all_flag(tmp_path, monkeypatch):
    cfg = _warm_cfg(tmp_path)
    captured = {}
    monkeypatch.setattr("geosorter.cli.warm_library", _fake_warm(captured))

    result = CliRunner().invoke(cli, ["warm-proxies", "--all", "--yes", "--config", str(cfg)])

    assert result.exit_code == 0, result.output
    # --all → whole-library pass (batch_id None); the verb forces proxy warming on
    # regardless of the config's warm_proxies (default False here).
    assert captured == {"batch_id": None, "warm_proxies": True}
    assert "Warm complete" in result.output
    assert "proxies warmed:  2" in result.output


def test_warm_proxies_batch_flag(tmp_path, monkeypatch):
    cfg = _warm_cfg(tmp_path)
    captured = {}
    monkeypatch.setattr("geosorter.cli.warm_library", _fake_warm(captured))

    result = CliRunner().invoke(
        cli, ["warm-proxies", "--batch", "b1", "--yes", "--config", str(cfg)]
    )

    assert result.exit_code == 0, result.output
    assert captured == {"batch_id": "b1", "warm_proxies": True}


def test_warm_proxies_shows_progress(tmp_path, monkeypatch):
    # The verb wires on_plan (total) + progress (per-file) into warm_library and
    # renders a live "[done/total] <filename>" status line during the pass.
    cfg = _warm_cfg(tmp_path)
    from geosorter.derived import EvictionResult
    from geosorter.warm import WarmResult

    def fake(cfg_obj, batch_id=None, *, on_plan=None, progress=None, **kwargs):
        assert on_plan is not None and progress is not None
        on_plan(2)
        progress("DJI_0001.MP4")
        progress("DJI_0002.MP4")
        return WarmResult(
            batch_id=batch_id,
            warmed=2,
            eviction=EvictionResult(bytes_before=0, bytes_after=0, deleted=0, skipped=0),
            proxies_warmed=1,
        )

    monkeypatch.setattr("geosorter.cli.warm_library", fake)
    result = CliRunner().invoke(cli, ["warm-proxies", "--all", "--yes", "--config", str(cfg)])

    assert result.exit_code == 0, result.output
    assert "/2]" in result.output  # the planned total
    assert "DJI_0002.MP4" in result.output  # the file being warmed
    assert "Warm complete" in result.output


def test_warm_proxies_show_ffmpeg_threads_flag(tmp_path, monkeypatch):
    cfg = _warm_cfg(tmp_path)
    captured = {}

    def fake(cfg_obj, batch_id=None, **kwargs):
        captured["verbose_ffmpeg"] = kwargs.get("verbose_ffmpeg")
        return _fake_warm({})(cfg_obj, batch_id, **kwargs)

    monkeypatch.setattr("geosorter.cli.warm_library", fake)

    result = CliRunner().invoke(
        cli, ["warm-proxies", "--all", "--show-ffmpeg", "--yes", "--config", str(cfg)]
    )
    assert result.exit_code == 0, result.output
    assert captured["verbose_ffmpeg"] is True

    # Default (flag omitted) → verbose_ffmpeg False.
    CliRunner().invoke(cli, ["warm-proxies", "--all", "--yes", "--config", str(cfg)])
    assert captured["verbose_ffmpeg"] is False


def test_warm_proxies_show_ffmpeg_in_help():
    result = CliRunner().invoke(cli, ["warm-proxies", "--help"])
    assert result.exit_code == 0
    assert "--show-ffmpeg" in result.output


def test_warm_proxies_requires_selection(tmp_path):
    cfg = _write_cfg(tmp_path)
    result = CliRunner().invoke(cli, ["warm-proxies", "--config", str(cfg)])
    assert result.exit_code != 0
    assert "--all" in result.output and "--batch" in result.output


def test_warm_proxies_mutually_exclusive(tmp_path):
    cfg = _write_cfg(tmp_path)
    result = CliRunner().invoke(
        cli, ["warm-proxies", "--all", "--batch", "b1", "--config", str(cfg)]
    )
    assert result.exit_code != 0


def test_warm_proxies_fresh_db_no_crash(tmp_path):
    # The REAL pass (no monkeypatch) on a never-organized library must not traceback
    # on the absent `files` table — the verb initializes the index schema first.
    cfg = tmp_path / "geosorter.toml"
    cfg.write_text(
        f"index_db_path = '{tmp_path / 'index.db'}'\n"
        f"geonames_db_path = '{tmp_path / 'geonames.db'}'\n"
        f"library_root = '{tmp_path / 'lib'}'\n"
        f"cache_dir = '{tmp_path / 'cache'}'\n"  # keep eviction off the real user cache
        "spatial_index = 'rtree'\n",
        encoding="utf-8",
    )
    (tmp_path / "lib").mkdir()
    result = CliRunner().invoke(cli, ["warm-proxies", "--all", "--yes", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert "Warm complete" in result.output
    assert "warmed:          0" in result.output


def test_warm_proxies_unset_library_root_clean_error(tmp_path):
    # A starter config with no library_root must fail with a clean ClickException,
    # not a raw Path(None) TypeError traceback (the proxy tier resolves off
    # library_root before the files query).
    cfg = _write_cfg(tmp_path)  # index/geonames/spatial_index only — no library_root
    result = CliRunner().invoke(cli, ["warm-proxies", "--all", "--yes", "--config", str(cfg)])
    assert result.exit_code != 0
    assert "library_root" in result.output
    assert "Traceback" not in result.output


def _feature_src(tmp_path: Path) -> Path:
    """A GeoNames source dir = committed fixtures + an allCountries.txt sample."""
    import shutil

    src = tmp_path / "src"
    src.mkdir()
    for f in FIXTURES.iterdir():
        shutil.copy(f, src / f.name)
    shutil.copy(src / "allCountries_sample.txt", src / "allCountries.txt")
    return src


def test_bootstrap_with_features(tmp_path):
    cfg = _write_cfg(tmp_path)
    src = _feature_src(tmp_path)
    result = CliRunner().invoke(
        cli,
        ["bootstrap", "--from", str(src), "--no-download", "--features",
         "--config", str(cfg)],
    )
    assert result.exit_code == 0, result.output
    assert "Bootstrap complete" in result.output
    assert "3 features" in result.output


def test_geocode_test_prints_candidates_and_choice(tmp_path):
    from geosorter import geonames_loader

    src = _feature_src(tmp_path)
    gn_db = tmp_path / "geonames.db"
    geonames_loader.load(gn_db, src, features=True)
    cfg = tmp_path / "geosorter.toml"
    cfg.write_text(f"geonames_db_path = '{gn_db}'\n", encoding="utf-8")
    # Query right at Rocky Mountain National Park (40.4, -105.6); `--` lets the
    # negative longitude through as an argument rather than an option.
    result = CliRunner().invoke(
        cli, ["geocode-test", "--config", str(cfg), "--", "40.4", "-105.6"]
    )
    assert result.exit_code == 0, result.output
    assert "Rocky Mountain National Park" in result.output
    assert "nearest_feature" in result.output


def test_resolve_host_default_is_loopback_no_warn():
    from geosorter.cli import _resolve_host

    assert _resolve_host(None) == ("127.0.0.1", False)


def test_resolve_host_nonloopback_warns():
    from geosorter.cli import _resolve_host

    assert _resolve_host("0.0.0.0") == ("0.0.0.0", True)


def test_resolve_host_explicit_loopback_no_warn():
    from geosorter.cli import _resolve_host

    assert _resolve_host("127.0.0.1") == ("127.0.0.1", False)


def test_serve_binds_loopback_by_default(tmp_path, monkeypatch):
    cfg = _write_cfg(tmp_path)
    captured = {}
    monkeypatch.setattr("geosorter.cli.api.create_app", lambda c: "APP")
    monkeypatch.setattr(
        "geosorter.cli.uvicorn.run",
        lambda app, **kwargs: captured.update(app=app, **kwargs),
    )
    result = CliRunner().invoke(cli, ["serve", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    loop = "asyncio:SelectorEventLoop" if sys.platform == "win32" else "auto"
    assert captured == {"app": "APP", "host": "127.0.0.1", "port": 8000, "loop": loop}
    assert "WARNING" not in result.output


def test_serve_explicit_host_warns(tmp_path, monkeypatch):
    cfg = _write_cfg(tmp_path)
    monkeypatch.setattr("geosorter.cli.api.create_app", lambda c: "APP")
    monkeypatch.setattr("geosorter.cli.uvicorn.run", lambda app, **kwargs: None)
    result = CliRunner().invoke(
        cli, ["serve", "--host", "0.0.0.0", "--config", str(cfg)]
    )
    assert result.exit_code == 0, result.output
    assert "WARNING" in result.output
    assert "0.0.0.0" in result.output


def test_geocode_test_without_bootstrap_is_clean_error(tmp_path):
    cfg = tmp_path / "geosorter.toml"
    cfg.write_text(f"geonames_db_path = '{tmp_path / 'absent.db'}'\n", encoding="utf-8")
    result = CliRunner().invoke(
        cli, ["geocode-test", "--config", str(cfg), "--", "40.0", "-105.0"]
    )
    assert result.exit_code != 0
    assert "bootstrap" in result.output.lower()


def test_stitch_bench_errors_when_hugin_absent(tmp_path, monkeypatch):
    # The Hugin check precedes any DB work, so a clean error needs no panorama.
    cfg = _write_cfg(tmp_path)
    monkeypatch.setattr("geosorter.cli.derived.find_hugin", lambda _d=None: None)
    result = CliRunner().invoke(cli, ["stitch-bench", "--config", str(cfg), "1"])
    assert result.exit_code != 0
    assert "Hugin" in result.output


def test_stitch_bench_errors_for_non_panorama(tmp_path, monkeypatch):
    from geosorter import db

    cfg = _write_cfg(tmp_path)
    # Pretend Hugin is present so the command reaches the not-a-panorama guard.
    monkeypatch.setattr("geosorter.cli.derived.find_hugin", lambda _d=None: {"x": "x"})
    conn = db.connect(tmp_path / "index.db", integrity_check=False)
    db.init_index_schema(conn)
    conn.execute(
        "INSERT INTO files(geonameid, place_string, dest_path, filename, media_type, "
        "local_date, lat, lon, gps_source, sha256, status) "
        "VALUES (1,'P',?, 'a.JPG','photo','2024-07-04',40.0,-105.0,'exif','d','organized')",
        (str(tmp_path / "a.JPG"),),
    )
    conn.commit()
    conn.close()
    result = CliRunner().invoke(cli, ["stitch-bench", "--config", str(cfg), "1"])
    assert result.exit_code != 0
    assert "not an organized panorama" in result.output


# --- proxy-bench verb (#124) ------------------------------------------------ #
def test_proxy_bench_errors_for_unknown_id(tmp_path):
    from geosorter import db

    cfg = _write_cfg(tmp_path)
    conn = db.connect(tmp_path / "index.db", integrity_check=False)
    db.init_index_schema(conn)
    conn.close()
    result = CliRunner().invoke(cli, ["proxy-bench", "--config", str(cfg), "999"])
    assert result.exit_code != 0
    assert "not found" in result.output


def test_proxy_bench_errors_for_non_video(tmp_path):
    from geosorter import db

    cfg = _write_cfg(tmp_path)
    conn = db.connect(tmp_path / "index.db", integrity_check=False)
    db.init_index_schema(conn)
    conn.execute(
        "INSERT INTO files(geonameid, place_string, dest_path, filename, media_type, "
        "local_date, lat, lon, gps_source, sha256, status) "
        "VALUES (1,'P',?, 'a.JPG','photo','2024-07-04',40.0,-105.0,'exif','d','organized')",
        (str(tmp_path / "a.JPG"),),
    )
    conn.commit()
    conn.close()
    result = CliRunner().invoke(cli, ["proxy-bench", "--config", str(cfg), "1"])
    assert result.exit_code != 0
    assert "not a video" in result.output


def test_set_admin_password_writes_hash(tmp_path):
    from geosorter import auth, config

    runner = CliRunner()
    cfg = tmp_path / "geosorter.toml"
    runner.invoke(cli, ["init-config", "--config", str(cfg)])
    # confirmation_prompt -> the password is entered twice.
    result = runner.invoke(
        cli, ["set-admin-password", "--config", str(cfg)], input="hunter2\nhunter2\n"
    )
    assert result.exit_code == 0, result.output
    loaded = config.load(cfg)
    assert loaded.admin_password_hash is not None
    assert auth.verify_password("hunter2", loaded.admin_password_hash)
    assert not auth.verify_password("wrong", loaded.admin_password_hash)


def test_set_admin_password_missing_config_errors(tmp_path):
    result = CliRunner().invoke(
        cli,
        ["set-admin-password", "--config", str(tmp_path / "nope.toml")],
        input="hunter2\nhunter2\n",
    )
    assert result.exit_code != 0
    assert "init-config" in result.output
