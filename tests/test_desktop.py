from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from geosorter import auth, bootstrap, clip_export, config, db, file_ops, geonames_loader
from geosorter.desktop import DesktopController, create_desktop_app
from geosorter.desktop_config import (index_version, prepare_upgrade, save_config,
                                     selected_config, validate_folders)
from geosorter.desktop_launcher import InstanceLock, listening_socket

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "geonames"
ORIGIN = "http://127.0.0.1:9876"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEOSORTER_CONFIG", raising=False)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "default_data_dir", lambda: data)
    monkeypatch.setattr(config, "default_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(config, "default_config_path", lambda: tmp_path / "settings.toml")
    (tmp_path / "incoming").mkdir()
    (tmp_path / "library").mkdir()
    return tmp_path


def controller(paths, **kwargs):
    return DesktopController(state_dir=paths / "desktop", checks=lambda: [{"name": "tools", "ok": True, "message": "Ready"}], **kwargs)


def configure(c, paths):
    return c.configure(str(paths / "incoming"), str(paths / "library"), apply=True)


def finish(c):
    if c.worker:
        c.worker.join(timeout=10)
        assert not c.worker.is_alive()
    if c.jobs:
        c.jobs.shutdown()


def test_first_run_no_library_app_or_media_changes(paths):
    c = controller(paths)
    assert c.library is None
    assert c.snapshot()["state"] == "setup"
    (paths / "incoming" / "keep.jpg").write_bytes(b"original")
    configure(c, paths)
    assert c.library is None
    assert (paths / "incoming" / "keep.jpg").read_bytes() == b"original"
    assert not list((paths / "library").iterdir())
    bootstrap.run(c.cfg, source=FIXTURES)
    c.recheck()
    assert c.snapshot()["state"] == "ready"
    finish(c)


def test_configuration_preserves_comments_and_backup(paths):
    file = paths / "settings.toml"
    original = '# keep me\nfeature_proximity_km = 8.0 # tuned\ninbox_path = "old"\n'
    file.write_text(original)
    save_config(file, {"inbox_path": "C:\\O'Brien\\日本"})
    text = file.read_text(encoding="utf-8")
    assert "# keep me" in text and "# tuned" in text
    assert config.load(file).inbox_path == Path("C:\\O'Brien\\日本")
    assert file.with_suffix(".toml.bak").read_text() == original


@pytest.mark.parametrize("kind", ["same", "nested", "nonempty", "missing"])
def test_reject_bad_folder_pairs(paths, kind):
    inbox, library = paths / "incoming", paths / "library"
    if kind == "same":
        library = inbox
    elif kind == "nested":
        library = inbox / "child"
        library.mkdir()
    elif kind == "nonempty":
        (library / "existing.jpg").write_bytes(b"keep")
    else:
        library = paths / "missing"
    with pytest.raises(ValueError):
        validate_folders(inbox, library, new=True)


def test_selected_config_ignores_developer_environment(paths, monkeypatch):
    monkeypatch.setenv("GEOSORTER_CONFIG", "bad.toml")
    assert selected_config(None, paths) == config.default_config_path()
    assert selected_config(paths / "explicit.toml", paths) == paths / "explicit.toml"


def test_config_write_failure_does_not_leave_new_catalog(paths, monkeypatch):
    from geosorter import desktop
    c = controller(paths)
    monkeypatch.setattr(desktop, "save_config", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        configure(c, paths)
    assert not c.cfg.index_db_path.exists()
    assert not c.config_path.exists()


def test_missing_catalog_never_replaced(paths):
    save_config(config.default_config_path(), {"inbox_path": str(paths / "incoming"), "library_root": str(paths / "library")})
    c = controller(paths)
    assert c.snapshot()["state"] == "recovery"
    assert "catalog is missing" in c.error
    assert not c.cfg.index_db_path.exists()


def test_malformed_configuration_is_recovery(paths):
    config.default_config_path().write_text("inbox_path = [broken")
    c = controller(paths)
    assert c.snapshot()["state"] == "recovery"
    assert c.library is None


def test_disconnected_library_retains_config(paths):
    c = controller(paths)
    configure(c, paths)
    bootstrap.run(c.cfg, source=FIXTURES)
    c.recheck()
    original = c.config_path.read_bytes()
    (paths / "library").rename(paths / "offline")
    assert c.snapshot()["state"] == "recovery"
    assert c.config_path.read_bytes() == original
    finish(c)


def test_bootstrap_failure_preserves_database(paths, monkeypatch):
    cfg = config.load()
    bootstrap.run(cfg, source=FIXTURES)
    original = cfg.geonames_db_path.read_bytes()
    monkeypatch.setattr(geonames_loader, "load", lambda *a, **kw: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        bootstrap.run(cfg, source=FIXTURES)
    assert cfg.geonames_db_path.read_bytes() == original
    assert bootstrap.ready(cfg.geonames_db_path)


@pytest.fixture
def detailed_source(paths):
    source = paths / "place-source"
    shutil.copytree(FIXTURES, source)
    shutil.copy2(source / "allCountries_sample.txt", source / "allCountries.txt")
    return source


def test_detailed_places_completion_survives_other_jobs_and_restart(paths, detailed_source):
    c = controller(paths, bootstrap_fn=lambda cfg, **kw: bootstrap.run(
        cfg, source=detailed_source, features=kw["features"]))
    configure(c, paths)
    bootstrap.run(c.cfg, source=FIXTURES)
    assert not c.snapshot()["extras"]["detailed_places"]
    c.start_job("features")
    c.worker.join(10)
    assert c.job["state"] == "done"
    assert c.snapshot()["extras"]["detailed_places"]
    library, worker, job = c.library, c.worker, dict(c.job)
    web = client(c)
    login_desktop(web, c)
    response = web.post("/api/desktop/jobs", json={"kind": "features"})
    assert response.status_code == 200
    assert response.json() == {"already_installed": True}
    assert c.library is library and c.worker is worker and c.job == job
    # The latest setup job is a different Extra; completion must follow the DB.
    c.job = {"job_id": "other", "kind": "untrunc", "state": "done", "phase": "done"}
    c._persist_job()
    finish(c)
    reopened = controller(paths)
    try:
        assert reopened.snapshot()["extras"]["detailed_places"]
        assert reopened.start_job("features") == {"already_installed": True}
        assert reopened.job["kind"] == "untrunc"
    finally:
        finish(reopened)


def test_existing_detailed_database_recognized_without_setup_history(paths, detailed_source):
    c = controller(paths)
    configure(c, paths)
    geonames_loader.load(c.cfg.geonames_db_path, detailed_source, features=True)
    try:
        c.recheck()
        assert c.job is None
        assert c.snapshot()["extras"]["detailed_places"]
    finally:
        finish(c)


def test_empty_detailed_download_fails_and_can_retry(paths, detailed_source):
    feature_file = detailed_source / "allCountries.txt"
    valid = feature_file.read_bytes()
    feature_file.write_text("")
    c = controller(paths, bootstrap_fn=lambda cfg, **kw: bootstrap.run(
        cfg, source=detailed_source, features=kw["features"]))
    configure(c, paths)
    bootstrap.run(c.cfg, source=FIXTURES)
    original = c.cfg.geonames_db_path.read_bytes()
    c.start_job("features")
    c.worker.join(10)
    assert c.job["state"] == "error"
    assert "no usable" in c.job["message"]
    assert not c.snapshot()["extras"]["detailed_places"]
    assert c.cfg.geonames_db_path.read_bytes() == original
    feature_file.write_bytes(valid)
    c.start_job("features")
    c.worker.join(10)
    assert c.job["state"] == "done"
    assert c.snapshot()["extras"]["detailed_places"]
    finish(c)


def test_failed_detailed_refresh_preserves_installed_status(paths, detailed_source):
    cfg = config.load()
    bootstrap.run(cfg, source=detailed_source, features=True)
    original = cfg.geonames_db_path.read_bytes()
    (detailed_source / "allCountries.txt").write_text("")
    with pytest.raises(ValueError, match="no usable"):
        bootstrap.run(cfg, source=detailed_source, features=True)
    assert cfg.geonames_db_path.read_bytes() == original
    assert bootstrap.features_ready(cfg.geonames_db_path)
    bootstrap.run(cfg, source=FIXTURES)
    assert bootstrap.features_ready(cfg.geonames_db_path)  # city refresh retains details


def test_missing_or_invalid_detailed_database_is_not_installed(paths):
    missing = paths / "missing.db"
    assert not bootstrap.features_ready(missing)
    assert not missing.exists()
    missing.write_bytes(b"invalid database")
    assert not bootstrap.features_ready(missing)


def test_duplicate_job_and_quit_drain(paths):
    started, release, stopped = threading.Event(), threading.Event(), threading.Event()
    def run(cfg, **kwargs):
        started.set()
        assert release.wait(10)
        bootstrap.run(cfg, source=FIXTURES)
    c = controller(paths, bootstrap_fn=run, on_quit=stopped.set)
    configure(c, paths)
    job = c.start_job("cities")
    assert started.wait(3)
    assert c.start_job("cities")["job_id"] == job["job_id"]
    assert c.request_quit()["busy"]
    c.request_quit(True)
    assert not stopped.is_set()
    with pytest.raises(ValueError, match="busy"):
        c.start_job("features")
    release.set()
    assert stopped.wait(10)
    assert c.closed


def test_job_interrupted_state_survives_restart(paths):
    state = paths / "desktop"
    state.mkdir()
    (state / "setup-job.json").write_text(json.dumps({"job_id": "old", "kind": "cities", "state": "running", "phase": "indexing"}))
    c = controller(paths)
    assert c.job["state"] == "interrupted"
    assert c.active() == []


def client(c):
    result = TestClient(create_desktop_app(c, origin=ORIGIN), base_url=ORIGIN)
    result.headers["Origin"] = ORIGIN
    return result


def login_desktop(client, c):
    assert client.post("/api/desktop/session", json={"token": c.secret}).status_code == 200


def test_quit_tracks_clip_worker_and_drains_a_download(paths, monkeypatch):
    started, release, stopped = threading.Event(), threading.Event(), threading.Event()
    c = controller(paths, on_quit=stopped.set)
    configure(c, paths)
    bootstrap.run(c.cfg, source=FIXTURES)
    c.recheck()
    path = paths / "library" / "flight.mp4"
    path.write_bytes(b"input")
    output = paths / "result" / "clip.mp4"
    output.parent.mkdir()

    def render(*args):
        started.set()
        assert release.wait(5)
        output.write_bytes(b"exported bytes")
        return clip_export.ClipFile(output, file_ops.stamp(output))

    monkeypatch.setattr(clip_export, "render", render)
    monkeypatch.setattr(clip_export, "probe", lambda *_: clip_export.Media(640, 360, Fraction(30), 30, False, None))
    index = db.connect(c.cfg.index_db_path)
    try:
        index.execute("INSERT INTO files(id,dest_path,filename,media_type,status,sha256,lat,lon) "
                      "VALUES(1,?,?,'video','organized',?,40,-105)", (str(path), path.name, file_ops.stable_hash(path)))
        index.commit()
    finally:
        index.close()
    with client(c) as web:
        base = "/api/clip-export"
        assert web.get(f"{base}/sources/1").status_code == 401
        login_desktop(web, c)
        item = web.get(f"{base}/sources/1").json()["sources"][0]
        job = web.post(base, json={"ranges": [{"file_id": 1, "version": item["version"],
                                              "start_s": 0, "end_s": 1}]}).json()["job_id"]
        try:
            assert started.wait(3)
            assert c.request_quit()["busy"]
            assert any(j["kind"] == "clip" for j in c.active())
        finally:
            release.set()
        deadline = time.monotonic() + 5
        while c.active() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert web.get(f"{base}/download/{job}").content == b"exported bytes"
        with c.jobs.download_clip(job):
            assert c.request_quit()["busy"]
            assert c.request_quit(wait=True)["closing"]
            assert not stopped.wait(0.1)
            assert output.is_file()
        assert stopped.wait(5)
        assert c.closed and not output.exists() and path.read_bytes() == b"input"


def test_desktop_compresses_ui_assets_before_library_setup(paths):
    c = controller(paths)
    spa = paths / "webui"
    spa.mkdir()
    data = b"map engine" * 2048
    (spa / "map.js").write_bytes(data)
    app = create_desktop_app(c, origin=ORIGIN, spa_dir=spa)
    with TestClient(app, base_url=ORIGIN) as web:
        assert c.library is None
        compressed = web.get("/map.js", headers={"Accept-Encoding": "gzip"})
        assert compressed.status_code == 200 and compressed.content == data
        assert compressed.headers["content-encoding"] == "gzip"
        plain = web.get("/map.js", headers={"Accept-Encoding": "identity"})
        assert "content-encoding" not in plain.headers and plain.content == data
    finish(c)


def test_desktop_session_host_origin_and_diagnostics(paths):
    c = controller(paths)
    web = client(c)
    assert web.get("/api/desktop/status").status_code == 401
    assert web.post("/api/desktop/session", json={"token": "wrong"}).status_code == 401
    login_desktop(web, c)
    assert web.get("/api/desktop/status").status_code == 200
    for headers in ({"Origin": "https://evil.invalid"}, {"Host": "evil.invalid"}):
        assert web.post("/api/desktop/configure", json={}, headers=headers).status_code == 403
    assert web.post("/api/desktop/choose", json={"kind": "folder"}).json() == {"path": None}
    payload = web.get("/api/desktop/diagnostics").text
    assert c.secret not in payload and c.cookie not in payload and str(paths) not in payload


def test_existing_admin_password_required_for_settings(paths):
    c = controller(paths)
    configure(c, paths)
    save_config(c.config_path, {"admin_password_hash": auth.hash_password("test-password")})
    c.recheck()
    web = client(c)
    login_desktop(web, c)
    assert web.post("/api/desktop/configure", json={"inbox_path": str(paths / "incoming"), "library_root": str(paths / "library")}).status_code == 401
    token = web.post("/api/desktop/login", json={"password": "test-password"}).json()["token"]
    web.headers["Authorization"] = "Bearer " + token
    assert web.post("/api/desktop/retry", json={}).status_code == 200


def test_forward_schema_refused_and_upgrade_backup(paths):
    c = controller(paths)
    configure(c, paths)
    prepare_upgrade(c.cfg, c.config_path, c.state_dir)
    backups = list((c.state_dir / "backups").glob("*/index.db"))
    assert len(backups) == 1
    with sqlite3.connect(c.cfg.index_db_path) as conn:
        conn.execute("UPDATE schema_version SET version=?", (db.SCHEMA_VERSION + 1,))
    with pytest.raises(ValueError, match="newer"):
        index_version(c.cfg.index_db_path)
    with sqlite3.connect(c.cfg.index_db_path) as conn:
        with pytest.raises(ValueError, match="newer"):
            db.init_index_schema(conn)
        assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION + 1


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop instance mutex")
def test_socket_fallback_and_instance_lock(paths):
    first = listening_socket(0)
    second = listening_socket(first.getsockname()[1])
    try:
        assert first.getsockname()[1] != second.getsockname()[1]
    finally:
        first.close()
        second.close()
    one, two = InstanceLock(paths), InstanceLock(paths)
    try:
        assert one.acquire()
        assert not two.acquire()
    finally:
        one.close()
    assert two.acquire()
    two.close()


def test_hugin_validation_executes_every_tool_and_rejects_broken_binary(monkeypatch):
    from types import SimpleNamespace
    from geosorter import desktop
    tools = {"pto_gen": "pto_gen.exe", "nona": "nona.exe", "enblend": "enblend.exe"}
    monkeypatch.setattr(desktop.derived, "find_hugin", lambda path: tools)
    calls = []
    def run(args, **kwargs):
        calls.append(args[0])
        return SimpleNamespace(returncode=0, stdout="Usage: test", stderr="")
    monkeypatch.setattr(desktop.subprocess, "run", run)
    assert desktop.validate_hugin("example") == tools
    assert calls == list(tools.values())
    monkeypatch.setattr(desktop.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=3221225781, stdout="", stderr=""))
    with pytest.raises(ValueError, match="Reinstall Hugin"):
        desktop.validate_hugin("example")
