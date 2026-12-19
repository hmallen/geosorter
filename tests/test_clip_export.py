"""Exercise split exports against real MP4s in disposable libraries only."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from geosorter import (
    api, auth, clip_export, clip_media, db, file_ops, geonames_loader, grouping, jobs,
    organize, pathing, retag, undo,
)
from geosorter.config import Config

BASE = "/api/clip-export"
FIXTURES = Path(__file__).parent / "fixtures" / "media"
requires_tools = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg tools not installed"
)


def run_media(*args):
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", *map(str, args)],
        check=True, capture_output=True, timeout=60,
    ).stdout


def add_video(config, index, file_id, video, stamp, *, duration=6, sibling=None):
    path = config.library_root / (
        f"DJI_{file_id:04}.MP4" if sibling is None else f"DJI_{file_id:04}_{sibling:03}.MP4"
    )
    shutil.copyfile(video, path)
    digest = file_ops.stable_hash(path)
    dest = str(path)
    if path.drive:
        dest = pathing.add_long_prefix(dest)
    if sibling is not None:
        index.execute(
            "INSERT INTO file_companions(primary_file_id,dest_path,companion_type) VALUES(?,?,'other')",
            (file_id, dest),
        )
    else:
        index.execute(
            "INSERT INTO files(id,dest_path,filename,media_type,status,sha256,lat,lon,"
            "duration_s,capture_ts_local,place_string,batch_id) "
            "VALUES(?,?,?,'video','organized',?,40,-105,?,?,'Boulder','flight')",
            (file_id, dest, path.name, digest, duration, stamp),
        )
    index.execute(
        "INSERT INTO moves(file_id,source_path,dest_path,source_sha256,dest_sha256,status,batch_id) "
        "VALUES(?,?,?,?,?,'source_deleted','flight')",
        (file_id if sibling is None else None, str(config.inbox_path / path.name), dest, digest, digest),
    )
    index.commit()
    return path


@pytest.fixture
def library(tmp_path):
    cfg = Config(
        library_root=tmp_path / "Summer trip ü", inbox_path=tmp_path / "inbox",
        index_db_path=tmp_path / "index.db", geonames_db_path=tmp_path / "geo.db",
        cache_dir=tmp_path / "cache",
    )
    cfg.library_root.mkdir()
    cfg.inbox_path.mkdir()
    conn = db.connect(cfg.index_db_path)
    db.init_index_schema(conn)
    manager = jobs.JobManager(cfg)
    try:
        with TestClient(api.create_app(cfg, job_manager=manager)) as client:
            yield cfg, conn, client, manager
    finally:
        manager.shutdown()
        conn.close()


def sources(client, anchor=1):
    result = client.get(f"{BASE}/sources/{anchor}")
    assert result.status_code == 200, result.text
    return result.json()["sources"]


def request_for(items, start=0, end=None, audio=True):
    ranges = [
        dict(file_id=s["file_id"], companion_id=s["companion_id"], version=s["version"],
             start_s=0, end_s=s["duration_s"])
        for s in items
    ]
    ranges[0]["start_s"] = start
    if end is not None:
        ranges[-1]["end_s"] = end
    return {"ranges": ranges, "include_audio": audio, "confirm_join": len(ranges) > 1}


def submit(client, body):
    response = client.post(BASE, json=body)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def finish(client, job_id, state="done"):
    deadline = time.monotonic() + 20
    previous = -1
    while time.monotonic() < deadline:
        response = client.get(f"{BASE}/status/{job_id}")
        assert response.status_code == 200
        status = response.json()
        assert previous <= status["progress"] <= 1
        previous = status["progress"]
        if status["state"] not in ("pending", "running"):
            assert status["state"] == state, status
            return status
        time.sleep(0.02)
    pytest.fail("Clip job did not finish")


def digest_tree(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


def test_protected_routes_reject_viewers_even_for_sources_status_and_download(library):
    cfg, _, _, _ = library
    cfg = replace(cfg, admin_password_hash=auth.hash_password("qa", iterations=1))
    with TestClient(api.create_app(cfg)) as client:
        for path in ("sources/1", "status/job", "download/job"):
            assert client.get(f"{BASE}/{path}").status_code == 401
        assert client.post(BASE, json={}).status_code == 401
        assert client.post(f"{BASE}/cancel/job").status_code == 401
        token = client.post("/api/login", json={"password": "qa"}).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        assert client.get(f"{BASE}/status/job").status_code == 404
        assert client.get(f"{BASE}/download/job").status_code == 410
        assert client.post(f"{BASE}/cancel/job").status_code == 409


@pytest.mark.parametrize("change", [
    "media_type='photo'", "capture_kind='hyperlapse'", "status='quarantined'", "lat=NULL", "lon=NULL",
])
def test_only_ordinary_organized_videos(library, change):
    cfg, index, client, _ = library
    add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None)
    index.execute(f"UPDATE files SET {change}")
    index.commit()
    assert client.get(f"{BASE}/sources/1").status_code == 404


def test_client_cannot_supply_paths_nonfinite_times_or_unbounded_requests(library):
    _, _, client, _ = library
    part = dict(file_id=1, start_s=0, end_s=3, version="f" * 32)
    for change in (
        {"path": "somewhere.mp4"}, {"file_id": -1}, {"file_id": True}, {"file_id": 2**63},
        {"start_s": -1}, {"start_s": "NaN"}, {"start_s": "Infinity"}, {"end_s": False},
        {"start_s": 3}, {"end_s": 0}, {"end_s": clip_export.MAX_SECONDS + 1},
    ):
        assert client.post(BASE, json={"ranges": [{**part, **change}]}).status_code == 422
    for count in (0, 2, clip_export.MAX_PARTS + 1):
        assert client.post(BASE, json={"ranges": [part] * count}).status_code == 422
    for value in ("1e500", "Infinity", "-Infinity", "NaN"):
        raw = json.dumps({"ranges": [{**part, "end_s": "invalid"}]}).replace('"invalid"', value)
        result = client.post(BASE, content=raw, headers={"Content-Type": "application/json"})
        assert result.status_code == 422
    assert client.post(BASE, json={"ranges": [part], "output": "x.mp4"}).status_code == 422


def test_outside_library_or_missing_sources_are_never_probed(library, monkeypatch):
    cfg, index, client, _ = library
    add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None)
    monkeypatch.setattr(clip_export, "probe", lambda *_: pytest.fail("unexpected probe"))
    for path in (FIXTURES / "h264_tiny.mp4", cfg.library_root / "gone.mp4"):
        index.execute("UPDATE files SET dest_path=?", (str(path),))
        index.commit()
        assert "error" in sources(client)[0]
    assert not list(cfg.library_root.glob("**/clip.mp4"))


@requires_tools
def test_uses_rolling_end_offsets_and_only_contiguous_ordered_ranges(library):
    cfg, index, client, _ = library
    video = FIXTURES / "h264_tiny.mp4"
    add_video(cfg, index, 3, video, "2024-07-05T00:00:11+00:00", duration=1)
    add_video(cfg, index, 1, video, "2024-07-04T23:59:59Z", duration=10)
    add_video(cfg, index, 2, video, "2024-07-04T17:00:00-07:00", duration=1)
    add_video(cfg, index, 4, video, "2024-07-05T00:00:14.001Z", duration=1)
    items = sources(client, 2)
    assert [s["file_id"] for s in items] == [1, 2, 3]
    other = sources(client, 4)
    assert len(other) == 1
    for chosen in ([items[0], items[2]], items[::-1], [items[0], items[0]], [items[2], *other]):
        assert client.post(BASE, json=request_for(chosen)).status_code == 409
    body = request_for(items)
    body["ranges"][1]["start_s"] = 0.2
    assert client.post(BASE, json=body).status_code == 422
    for start, end in [(0, 2), (0.01, 0.011), (1, 1.5)]:
        assert client.post(BASE, json=request_for(items[:1], start, end)).status_code == 422


@requires_tools
def test_source_identity_stale_after_undo_retag_repair_or_replacement(library):
    cfg, index, client, _ = library
    path = add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None)
    body = request_for(sources(client))
    etag = client.get("/api/library").headers["etag"]
    index.execute("UPDATE files SET place_string='Seattle'")
    index.commit()
    assert client.get("/api/library", headers={"If-None-Match": etag}).status_code == 200
    assert client.post(BASE, json=body).status_code == 409
    body = request_for(sources(client))
    index.execute("UPDATE files SET sha256='different'")
    index.commit()
    assert client.post(BASE, json=body).status_code == 409
    body = request_for(sources(client))
    shutil.copyfile(FIXTURES / "h265_tiny.mp4", path)
    assert client.post(BASE, json=body).status_code == 409
    # Even a fresh stat cannot authorize bytes that disagree with the catalog.
    job_id = submit(client, request_for(sources(client)))
    assert "changed" in finish(client, job_id, "error")["error"]
    assert client.get(f"{BASE}/download/{job_id}").status_code == 409
    index.execute("DELETE FROM moves")
    index.execute("DELETE FROM files")
    index.commit()
    assert client.post(BASE, json=body).status_code == 404
    assert not list(cfg.cache_dir.rglob("*.mp4"))


@requires_tools
def test_real_import_export_retag_and_undo(library):
    cfg, _, client, _ = library
    geonames_loader.load(cfg.geonames_db_path, FIXTURES.parent / "geonames", spatial_index="rtree")
    for fixture, target in (("h265_tiny.mp4", "DJI_0089.MP4"), ("h265_tiny.SRT", "DJI_0089.SRT"),
                            ("h264_tiny.mp4", "DJI_0089_001.MP4")):
        shutil.copyfile(FIXTURES / fixture, cfg.inbox_path / target)
    before = digest_tree(cfg.inbox_path)
    report = organize.run_organize(cfg, assume_yes=True)
    assert report.organized == 1 and report.companions == 2
    items = sources(client)
    assert len(items) == 2 and items[1]["filename"].endswith("_001.MP4")
    body = request_for(items, 0.8, 0.3)
    job = submit(client, body)
    assert finish(client, job)["duration_s"] == 0.5
    assert organize.verify_library(cfg).ok == 3
    assert retag.retag_file(cfg, 1, 40.015, -105.27).status == "retagged"
    assert client.post(BASE, json=body).status_code == 409
    assert len(sources(client)) == 2
    undo.run_undo(cfg)
    assert client.get(f"{BASE}/sources/1").status_code == 404
    assert before == digest_tree(cfg.inbox_path)


@requires_tools
def test_result_limit_keeps_a_live_transfer_but_refuses_new_downloads(library, monkeypatch):
    cfg, index, client, manager = library
    add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None)
    body = request_for(sources(client))
    first = finish(client, submit(client, body))["job_id"]
    with manager.download_clip(first) as path:
        newer = [finish(client, submit(client, body))["job_id"] for _ in range(3)]
        assert path.exists()
        assert client.get(f"{BASE}/download/{first}").status_code == 410
    assert not path.exists()
    for job_id in newer:
        assert client.get(f"{BASE}/download/{job_id}").status_code == 200
    monkeypatch.setattr(clip_export, "DOWNLOAD_TTL", 0.15)
    latest = submit(client, body)
    finish(client, latest)
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and len(list(cfg.cache_dir.rglob("clip.mp4"))) > 2:
        time.sleep(0.025)
    assert len(list(cfg.cache_dir.rglob("clip.mp4"))) == 2
    assert client.get(f"{BASE}/download/{latest}").status_code == 410


@requires_tools
def test_real_h264_hevc_join_without_audio_and_numbered_companions(library):
    cfg, index, client, manager = library
    add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None, duration=None)
    for number in (10, 2, 1):
        add_video(cfg, index, 1, FIXTURES / "h265_tiny.mp4", None, sibling=number)
    items = sources(client)
    assert [item["filename"] for item in items] == [
        "DJI_0001.MP4", "DJI_0001_001.MP4", "DJI_0001_002.MP4", "DJI_0001_010.MP4",
    ]
    assert all(s["gap_s"] is None for s in items)
    assert not items[2]["sequence_jump"] and items[3]["sequence_jump"]
    assert all(s["path"] == s["filename"] for s in items)
    before = digest_tree(cfg.library_root)
    body = request_for(items[:3], start=0.7, end=0.4)
    job_id = submit(client, body)
    status = finish(client, job_id)
    assert status["duration_s"] == 1.7 and status["progress"] == 1
    assert "path" not in status
    with manager.download_clip(job_id) as path:
        assert not path.is_relative_to(cfg.library_root)
        streams = clip_media._read_info(path)["streams"]
        assert len(streams) == 1 and streams[0]["nb_frames"] == "51"
        assert any(j["kind"] == "download" for j in manager.active_jobs())
        manager._expire(job_id)
        assert client.get(f"{BASE}/download/{job_id}").status_code == 410
        assert path.exists()  # a download already in progress is allowed to finish
    assert not path.exists() and digest_tree(cfg.library_root) == before
    assert manager.clip_status(job_id).state == "expired"


@pytest.mark.parametrize("stem", ["DJI_0003", "DJI_20240825165234_0001_D"])
def test_missing_first_part_and_long_sequence_use_the_importers_actual_names(library, monkeypatch, stem):
    cfg, index, client, _ = library
    files = [cfg.inbox_path / f"{stem}_{i:03}.MP4" for i in range(1, 36)]
    for src in files:
        src.write_bytes(src.name.encode())
    group, = grouping.group_companions(reversed(files))
    assert group.primary == files[0]
    primary = add_video(cfg, index, 1, group.primary, None)
    for src, kind in group.companions:
        dest = organize._companion_dest(str(primary), group.primary, src)
        shutil.copyfile(src, dest)
        digest = file_ops.stable_hash(dest)
        index.execute("INSERT INTO file_companions(primary_file_id,dest_path,companion_type) VALUES(1,?,?)",
                      (dest, kind))
        index.execute("INSERT INTO moves(source_path,dest_path,source_sha256,dest_sha256,status,batch_id) "
                      "VALUES(?,?,?,?,'source_deleted','flight')", (str(src), dest, digest, digest))
    index.commit()
    probed = []

    def probe(path, _signature):
        probed.append(path)
        return clip_media.Media(640, 360, Fraction(30), 30, False, None)

    monkeypatch.setattr(clip_export, "probe", probe)
    url = f"{BASE}/sources/1"
    result = client.get(url).json()
    assert len(probed) == clip_export.MAX_PARTS
    assert result["first"] == 0 and result["total"] == 35
    seen = set()
    while True:
        items = result["sources"]
        assert len(items) <= 2 * clip_export.MAX_PARTS - 1
        seen.update(s["filename"] for s in items)
        if len(seen) == 35:
            break
        assert items[-1]["companion_id"]
        current = result["first"] + len(items)
        result = client.get(url, params={"companion_id": items[-1]["companion_id"]}).json()
        assert result["first"] + len(result["sources"]) > current
    assert items[-1]["filename"].endswith(f"{stem}_035.MP4")
    plan = clip_export.build_plan(cfg, clip_export.ClipRequest(**request_for(items[-2:], 0.9, 0.1)))
    assert plan.frames == 6
    assert client.get(url, params={"companion_id": 9001}).status_code == 409


def test_cache_stays_outside_both_media_roots_and_recovers_only_orphaned_clips(library, tmp_path, monkeypatch):
    cfg, _, _, _ = library
    fallback = tmp_path / "scratch"
    monkeypatch.setattr(clip_export.tempfile, "gettempdir", lambda: str(fallback))
    for media_root in (cfg.library_root, cfg.inbox_path):
        root = clip_export._export_root(replace(cfg, cache_dir=media_root / "cache"))
        assert root.is_relative_to(fallback)
        assert not list(media_root.iterdir())
    stale = root / ("export-" + "a" * 32)
    current = root / ("export-" + "b" * 32)
    unknown = root / "export-vacation"
    for folder in (stale, current, unknown):
        folder.mkdir()
        (folder / "clip.mp4").write_bytes(b"temporary")
        (folder / "keep.txt").write_text("preserve me")
        if folder != current:
            old = time.time() - 90000
            os.utime(folder, (old, old))
    clip_export._export_root(replace(cfg, cache_dir=fallback))
    assert not (stale / "clip.mp4").exists()
    assert (current / "clip.mp4").is_file() and (unknown / "clip.mp4").is_file()
    assert len(list(root.glob("*/keep.txt"))) == 3


@requires_tools
def test_cancel_reaps_encoder_and_blocks_library_moves(library, monkeypatch):
    cfg, index, client, manager = library
    add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None, duration=1)
    body = request_for(sources(client))
    # Start real FFmpeg at a slow read rate. Assert cancellation terminates the
    # process, rather than merely flipping a flag on a job that is still writing.
    original = clip_media._command
    started = threading.Event()
    popen = subprocess.Popen
    processes = []

    def slow(plan, output):
        command = original(plan, output)
        pos = command.index("-ss")
        return [*command[:pos], "-readrate", "0.03", *command[pos:]]

    def spy(*args, **kwargs):
        child = popen(*args, **kwargs)
        processes.append(child)
        started.set()
        return child

    monkeypatch.setattr(clip_media, "_command", slow)
    monkeypatch.setattr(clip_media.subprocess, "Popen", spy)
    job_id = submit(client, body)
    try:
        assert started.wait(5)
        assert any(j["kind"] == "clip" for j in manager.active_jobs())
        assert client.post(BASE, json=body).status_code == 409
        for route in ("organize", "undo", "rescan"):
            assert client.post("/api/" + route).status_code == 409
        assert client.post("/api/retag", json={"file_id": 1, "lat": 0, "lon": 0}).status_code == 409
        assert client.get(f"{BASE}/download/{job_id}").status_code == 409
    finally:
        assert client.post(f"{BASE}/cancel/{job_id}").status_code == 200
    finish(client, job_id, "cancelled")
    assert processes and all(process.poll() is not None for process in processes)
    assert client.get(f"{BASE}/download/{job_id}").status_code == 409
    assert not list(cfg.cache_dir.rglob("*.mp4"))


@requires_tools
@pytest.mark.parametrize("failure", ["encode", "verification", "low-space", "catalog"])
def test_errors_never_publish_a_partial_file(library, monkeypatch, failure):
    cfg, index, client, _ = library
    add_video(cfg, index, 1, FIXTURES / "h264_tiny.mp4", None)
    body = request_for(sources(client))
    before = digest_tree(cfg.library_root)

    def encode(plan, output, cancel, progress):
        output.write_bytes(b"partial")
        if failure == "encode":
            raise clip_media.ClipError("Encoding failed")

    def space(*_):
        raise clip_media.ClipError("Low space", 507)

    def change(*_):
        other = db.connect(cfg.index_db_path)
        try:
            other.execute("UPDATE files SET lat=45")
            other.commit()
        finally:
            other.close()

    monkeypatch.setattr(clip_media, "encode", encode)
    if failure == "low-space":
        monkeypatch.setattr(clip_media, "check_space", space)
    if failure == "catalog":
        monkeypatch.setattr(clip_media, "verify", change)
    job_id = submit(client, body)
    status = finish(client, job_id, "error")
    assert status["error"] and str(cfg.library_root) not in status["error"]
    assert client.get(f"{BASE}/download/{job_id}").status_code == 409
    assert not list(cfg.cache_dir.rglob("*.mp4"))
    assert digest_tree(cfg.library_root) == before


def make_video(path, rate, number, *, audio=True):
    # A moving pattern, different hue and deterministic broadband audio let
    # us locate an individual frame/sample on either side of the join.
    sidecar = path.with_suffix(".srt")
    sidecar.write_text("1\n00:00:00,000 --> 00:00:05,000\nGPS private telemetry\n", encoding="utf-8")
    sound = [
        "-f", "lavfi", "-i", f"anoisesrc=r=48000:d=6:seed={number}:a=0.5",
    ] if audio else []
    run_media(
        "-f", "lavfi", "-i", f"testsrc2=size=192x108:duration=6:rate={rate}",
        *sound, "-i", sidecar, "-map", "0:v",
        *(["-map", "1:a", "-c:a", "aac", "-b:a", "160k"] if audio else []),
        "-map", f"{2 if audio else 1}:s", "-c:s", "mov_text", "-vf", f"hue=h={number * 90}",
        "-c:v", "libx264", "-threads", "2", "-g", "120", "-pix_fmt", "yuv420p",
        "-metadata", "title=Secret title", "-metadata", "location=+40.0-105.0/",
        "-metadata:s:v", "handler_name=Secret camera", path,
    )


def pictures(path):
    data = run_media("-i", path, "-map", "0:v", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1")
    return np.frombuffer(data, dtype=np.uint8).reshape(-1, 108 * 192).astype(np.int16)


def waveform(path):
    data = run_media("-i", path, "-map", "0:a", "-ac", "1", "-ar", "48000", "-f", "f32le", "pipe:1")
    return np.frombuffer(data, dtype=np.float32)


@requires_tools
@pytest.mark.parametrize("rate,sound", [
    (Fraction(24), (True, True)),
    (Fraction(24), (False, False)),
    (Fraction(30_000, 1001), (True, False)),
    (Fraction(60), (False, True)),
])
def test_frame_and_audio_accuracy_and_privacy(library, tmp_path, rate, sound):
    cfg, index, client, _ = library
    originals = []
    for n, stamp in enumerate(("2024-07-04T09:15:00-06:00", "2024-07-04T09:15:06-06:00")):
        video = tmp_path / f"video{n}.mp4"
        make_video(video, rate, n + 1, audio=sound[n])
        originals.append(add_video(cfg, index, n + 1, video, stamp))
    sidecar = originals[0].with_suffix(".SRT")
    sidecar.write_text("GPS private sidecar", encoding="utf-8")
    index.execute("INSERT INTO file_companions(primary_file_id, dest_path, companion_type) "
                  "VALUES(1, ?, 'srt')", (str(sidecar),))
    index.commit()
    before = digest_tree(cfg.library_root)
    marker = client.post("/api/video-markers", json={
        "file_id": 2, "time_s": 2.375, "note": "Secret river crossing",
    }).json()
    items = sources(client, 2)
    assert items[1]["markers"][0]["id"] == marker["id"]
    assert len(items) == 2
    body = request_for(items, 4.875, 2.375)
    job_id = submit(client, body)
    status = finish(client, job_id)
    download = client.get(f"{BASE}/download/{job_id}")
    assert download.status_code == 200
    assert "no-store" in download.headers["cache-control"]
    assert download.headers["content-type"] == "video/mp4"
    assert download.headers["content-disposition"] == 'attachment; filename="clip.mp4"'
    assert len(download.content) == status["size"]
    assert b"Secret" not in download.content and b"GPS private" not in download.content
    response = client.get(f"{BASE}/download/{job_id}", headers={"Range": "bytes=0-99"})
    assert response.status_code == 206 and response.content == download.content[:100]
    output = tmp_path / "download.mp4"
    output.write_bytes(download.content)
    info = clip_media._read_info(output)
    assert not info["chapters"]
    assert "location" not in str(info["format"]["tags"]).lower()
    assert [s["codec_name"] for s in info["streams"]] == (["h264", "aac"] if any(sound) else ["h264"])
    assert digest_tree(cfg.library_root) == before
    assert client.get("/api/video-markers").json()["markers"] == [marker]

    # Verify every output frame against the nearest five decoded source
    # frames, including the first, last and both sides of a non-keyframe cut.
    start = int(4.875 * rate + 0.5)
    end = int(2.375 * rate + 0.5)
    first, second = map(pictures, originals)
    expected = np.concatenate([first[start:], second[:end]])
    actual = pictures(output)
    assert actual.shape == expected.shape
    if rate == 24:
        assert len(actual) == 84 and status["duration_s"] == 3.5
    for i, frame in enumerate(actual):
        low = max(0, i - 2)
        errors = np.abs(expected[low:i + 3] - frame).mean(axis=1)
        assert errors[i - low] < 5
        assert errors[i - low] == errors.min(), f"wrong frame at {i}"

    if any(sound):
        decoded = waveform(output)
        boundary = round((len(first) - start) * 48000 / rate)
        assert abs(float(info["streams"][1]["duration"]) - len(actual) / float(rate)) < 0.002
        for n, present in enumerate(sound):
            offset = boundary - 12000 if n == 0 else boundary + 3000
            sample = decoded[offset:offset + 4096]
            if not present:
                assert np.max(np.abs(sample)) < 0.002
                continue
            original = waveform(originals[n])
            at = round(start * 48000 / rate) + offset if n == 0 else offset - boundary
            corr = np.correlate(original[at - 2000:at + 4096 + 2000], sample, "valid")
            assert abs(int(np.argmax(corr)) - 2000) <= 1


@requires_tools
def test_single_source_and_muted_export(library, tmp_path):
    cfg, index, client, _ = library
    original = tmp_path / "single.mp4"
    make_video(original, 24, 1)
    add_video(cfg, index, 1, original, None)
    items = sources(client)
    assert items[0]["audio"]
    body = request_for(items, 3.125, 4.5, audio=False)
    jid = submit(client, body)
    assert finish(client, jid)["duration_s"] == 1.375
    out = tmp_path / "muted.mp4"
    out.write_bytes(client.get(f"{BASE}/download/{jid}").content)
    assert len(clip_media._read_info(out)["streams"]) == 1
    assert len(pictures(out)) == 33


@pytest.mark.parametrize("changes", [
    {"color_transfer": "arib-std-b67"}, {"color_transfer": "smpte2084"},
    {"color_primaries": "bt2020"}, {"pix_fmt": "yuv420p10le"},
    {"avg_frame_rate": "24001/1000"}, {"width": 1919}, {"side_data_list": [{"rotation": 90}]},
])
def test_reject_unsupported_sources_before_render(changes):
    stream = dict(codec_type="video", codec_name="hevc", pix_fmt="yuv420p", width=1920,
                  height=1080, avg_frame_rate="24", r_frame_rate="24", nb_frames="144", duration="6")
    with pytest.raises(clip_media.ClipError):
        clip_media._media({"streams": [{**stream, **changes}]})


def test_cover_art_is_excluded_from_the_video_count():
    stream = dict(codec_type="video", codec_name="hevc", pix_fmt="yuv420p", width=1920,
                  height=1080, avg_frame_rate="24", r_frame_rate="24", nb_frames="144", duration="6")
    photo = dict(codec_type="video", codec_name="mjpeg", disposition={"attached_pic": 1})
    assert clip_media._media({"streams": [photo, stream]}).frames == 144
    with pytest.raises(clip_media.ClipError, match="one H.264"):
        clip_media._media({"streams": [stream, stream]})


@requires_tools
def test_incompatible_resolution_and_multichannel_audio_rejected_before_start(library, monkeypatch):
    cfg, index, client, _ = library
    for file_id in (1, 2):
        add_video(cfg, index, file_id, FIXTURES / "h264_tiny.mp4",
                  f"2024-07-04T09:15:0{file_id}-06:00", duration=1)
    first, second = sources(client)
    body = request_for([first, second])
    original = clip_export.probe

    def change_format(path, stamp):
        result = original(path, stamp)
        return replace(result, width=1920) if path.name.endswith("2.MP4") else result

    monkeypatch.setattr(clip_export, "probe", change_format)
    assert "resolution" in client.post(BASE, json=body).json()["detail"]
    monkeypatch.setattr(clip_export, "probe", lambda *args: replace(
        original(*args), audio=True, audio_error="Unsupported audio"))
    assert "audio" in client.post(BASE, json=body).json()["detail"]
    body["include_audio"] = False
    finish(client, submit(client, body))
