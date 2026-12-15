"""Exercise the actual Windows ZIP with a disposable v0.2.2 catalog.

Run after release_evidence.py --candidate-only. The driver needs the pinned
media tools on PATH. The packaged app receives only System32. This checks an
upgrade on the build host and cannot certify a clean Windows installation.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote

import httpx

from release_evidence import check_candidate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"


def _run(*args):
    return subprocess.run(
        args, check=True, capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW
    ).stdout


def _query(index, sql):
    with closing(sqlite3.connect(index)) as conn:
        return conn.execute(sql).fetchall()


def _prepare(previous, work):
    """Produce a real v7 database, including an SRT link and two annotations."""
    sys.path.insert(0, str((previous / "src").resolve()))
    from geosorter import __version__, config, db, geonames_loader, organize

    assert __version__ == "0.2.2" and db.SCHEMA_VERSION == 7, "Expected v0.2.2 source"
    inbox = work / "inbox"
    inbox.mkdir()
    settings = {
        "inbox_path": inbox,
        "library_root": work / "library",
        "index_db_path": work / "index.db",
        "geonames_db_path": work / "geo.db",
        "cache_dir": work / "cache",
        "proxy_cache_dir": work / "proxies",
        "proxy_hwaccel": "none",
    }
    cfg = work / "test.toml"
    cfg.write_text(
        "".join(f"{k} = {json.dumps(str(v))}\n" for k, v in settings.items()), encoding="utf-8"
    )
    geonames_loader.load(work / "geo.db", FIXTURES / "geonames", spatial_index="rtree")
    clip = inbox / "DJI_0001.MP4"
    _run(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=640x360:rate=24:duration=6",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-metadata",
        "creation_time=2024-07-04T15:15:00Z",
        str(clip),
    )
    clip.with_suffix(".SRT").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n[latitude: 40.015] [longitude: -105.27] [rel_alt: 15.0]\n\n",
        encoding="utf-8",
    )
    report = organize.run_organize(config.load(str(cfg)), assume_yes=True)
    assert report.organized == 1 and report.companions == 1, report
    with closing(sqlite3.connect(work / "index.db")) as conn:
        assert conn.execute("SELECT version FROM schema_version").fetchone() == (7,)
        sha = conn.execute("SELECT sha256 FROM files").fetchone()[0]
        conn.execute("INSERT INTO favorites(sha256) VALUES (?)", (sha,))
        conn.execute(
            "INSERT INTO video_markers(sha256,time_s,note) VALUES (?,2.375,'QA landmark')", (sha,)
        )
        conn.commit()

    for src, name in [
        ("h265_tiny.mp4", "DJI_0002.MP4"),
        ("h265_tiny.SRT", "DJI_0002.SRT"),
        ("dji_photo.jpg", "DJI_0003.JPG"),
    ]:
        shutil.copyfile(FIXTURES / "media" / src, inbox / name)
    return sha


@contextmanager
def _desktop(exe, work):
    state = work / "state"
    record = state / "instance.json"
    assert not record.exists(), "Unexpected running instance"
    env = os.environ.copy()
    env.update(PATH=str(Path(os.environ["SystemRoot"]) / "System32"), LC_ALL="C")
    env.pop("GEOSORTER_CONFIG", None)
    process = subprocess.Popen(
        [exe, "--config", work / "test.toml", "--state-dir", state, "--no-browser"],
        env=env,
        cwd=exe.parent,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    client = None
    try:
        for _ in range(360):
            if record.exists():
                break
            if process.poll() is not None:
                raise RuntimeError("Packaged desktop exited during startup")
            time.sleep(0.25)
        else:
            raise TimeoutError("Packaged desktop did not start")
        instance = json.loads(record.read_text(encoding="utf-8"))
        origin = f"http://127.0.0.1:{instance['port']}"
        client = httpx.Client(
            base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=45
        )
        for _ in range(120):
            try:
                if client.get("/api/desktop/health").is_success:
                    break
            except httpx.TransportError:
                pass
            time.sleep(0.25)
        else:
            raise TimeoutError("Packaged desktop did not become healthy")
        client.post("/api/desktop/session", json={"token": instance["token"]}).raise_for_status()
        yield client
    finally:
        if client is not None:
            try:
                client.post("/api/desktop/quit", json={"wait": True})
            except httpx.HTTPError:
                pass
            client.close()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=15)
            raise
        assert process.returncode == 0, f"Desktop exited with {process.returncode}"


def _job(client, action):
    start = client.post("/api/" + action, json={}).raise_for_status().json()
    for _ in range(360):
        job = client.get(f"/api/{action}/status/{start['job_id']}").raise_for_status().json()
        if job["state"] not in ("running", "pending", "queued"):
            assert job["state"] == "done" and not job.get("failures"), job
            return job
        time.sleep(0.25)
    raise TimeoutError(action)


def _cancel_playback(client, url, prefix):
    """Reproduce a Chrome seek on Windows, leaving the response partially read."""
    request = client.build_request("GET", url, headers={"Range": "bytes=0-"})
    for _ in range(3):
        with closing(HTTPConnection(request.url.host, request.url.port, timeout=10)) as conn:
            conn.request("GET", url, headers=dict(request.headers))
            with conn.getresponse() as stream:
                assert stream.status == 206 and stream.read(len(prefix)) == prefix
                # Allow more video to arrive. Signal EOF on the sending side,
                # then close with unread bytes, as Chrome does between seeks.
                time.sleep(0.1)
                conn.sock.shutdown(socket.SHUT_WR)
    assert client.get("/api/desktop/health").is_success


def _check_playback(client, features, work):
    assert len(features) == 3
    codecs = []
    for feature in features:
        props = feature["properties"]
        url = quote(props["path"], safe="/")
        if props["media_type"] == "video":
            assert props["has_track"]
            assert client.get(f"/api/track/{props['id']}").raise_for_status().json()["points"]
            response = client.get("/api/video/" + url).raise_for_status()
            output = work / f"play-{props['id']}.mp4"
            output.write_bytes(response.content)
            codec = _run(
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "csv=p=0",
                str(output),
            )
            assert codec.strip() == b"h264", codec
            _run("ffmpeg", "-xerror", "-v", "error", "-i", str(output), "-f", "null", "-")
            seek = client.get("/api/video/" + url, headers={"Range": "bytes=100-299"})
            assert seek.status_code == 206 and seek.content == response.content[100:300]
            if props["codec"] == "h264":
                _cancel_playback(client, "/api/video/" + url, response.content[:1024])
            codecs.append(props["codec"])
        else:
            preview = client.get("/api/thumb/" + url).raise_for_status()
            assert len(preview.content) > 200
    assert sorted(codecs) == ["h264", "h265"], codecs


def _exercise(exe, work, previous, version):
    sha = _prepare(previous, work)
    config = (work / "test.toml").read_bytes()
    index = work / "index.db"

    def inbox():
        return {p.name: p.read_bytes() for p in (work / "inbox").iterdir()}

    incoming = inbox()
    assert len(incoming) == 3
    for reopen in (False, True):
        with _desktop(exe, work) as client:
            status = client.get("/api/desktop/status").raise_for_status().json()
            assert status["state"] == "ready" and status["version"] == version, status.get("error")
            assets = exe.parent / "_internal/geosorter/webui/assets"
            scripts = [p for p in assets.glob("*.js") if p.stat().st_size > 1024]
            assert scripts, "No bundled scripts found"
            for script in scripts:
                response = client.get(
                    "/assets/" + script.name, headers={"Accept-Encoding": "gzip"}
                ).raise_for_status()
                assert response.headers.get("content-encoding") == "gzip"
                assert response.content == script.read_bytes()
                if script.name.startswith("maplibre-gl-"):
                    print("Map engine transfer", response.num_bytes_downloaded, "bytes")
                    assert response.num_bytes_downloaded <= 310_000
            assert _query(index, "SELECT version FROM schema_version") == [(8,)]
            assert not _query(index, "PRAGMA foreign_key_check")
            backups = list((work / "state/backups").glob("*/index.db"))
            assert len(backups) == 1 and _query(
                backups[0], "SELECT version FROM schema_version"
            ) == [(7,)]
            assert (backups[0].parent / "geosorter.toml").read_bytes() == config
            assert (work / "test.toml").read_bytes() == config
            assert _query(index, "SELECT sha256 FROM favorites") == [(sha,)]
            marker = client.get("/api/video-markers").raise_for_status().json()["markers"][0]
            assert marker["time_s"] == 2.375 and marker["note"] == "QA landmark"
            features = client.get("/api/library").raise_for_status().json()["features"]
            if not reopen:
                assert len(features) == 1 and features[0]["properties"]["is_favorite"]
                assert inbox() == incoming, "Setup changed inbox media"
                assert _job(client, "organize")["organized"] == 2
                features = client.get("/api/library").raise_for_status().json()["features"]
            _check_playback(client, features, work)
            if reopen:
                result = _job(client, "undo")
                assert result["restored"] == 3 and not result["conflicts"], result
                assert inbox() == incoming
                assert len(client.get("/api/library").json()["features"]) == 1
                assert len(client.get("/api/video-markers").json()["markers"]) == 1
        print(
            "Reopen and undo passed." if reopen else "Upgrade, import, tracks and playback passed."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Freshly built release candidate directory")
    parser.add_argument(
        "--previous", type=Path, required=True, help="Trusted GeoSorter v0.2.2 checkout"
    )
    args = parser.parse_args()
    if os.name != "nt" or not __debug__:
        parser.error("Use Windows and run without Python optimization.")
    candidate = check_candidate(args.directory)
    version = candidate["version"]
    name = f"GeoSorter-{version}-windows-x64.zip"
    print("Testing local ZIP with SHA-256", candidate["candidate_sha256"][name])
    with tempfile.TemporaryDirectory(prefix="geosorter-package-") as scratch:
        root = Path(scratch).resolve()
        assert root.parent == Path(tempfile.gettempdir()).resolve() and root.name.startswith(
            "geosorter-package-"
        )
        with zipfile.ZipFile(args.directory / name) as bundle:
            bundle.extractall(root)
        work = root / "Test folder ü"
        work.mkdir()
        _exercise(root / "GeoSorter/GeoSorter.exe", work, args.previous, version)


if __name__ == "__main__":
    main()
