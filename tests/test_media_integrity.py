"""End-to-end media preservation, restart and catalog regression tests."""

import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from shutil import copyfile

import pytest

from fastapi.testclient import TestClient

from geosorter import api, diagnose, file_ops, move_engine, organize, repair, rescan, setloc, undo
from tests.test_organize import MEDIA, _add, _factory, _index, _md, _setup

PHOTO = "DJI_0001.JPG"
VIDEO = "DJI_0003.MP4"
SIDE = "DJI_0003.SRT"


@pytest.fixture
def library(tmp_path):
    cfg, inbox, root = _setup(tmp_path)
    return (
        replace(cfg, cache_dir=tmp_path / "cache", proxy_cache_dir=tmp_path / "proxy"),
        inbox,
        root,
    )


def run(cfg, **kwargs):
    mapping = {
        PHOTO: _md(),
        VIDEO: _md(media_type="video", codec="h264", duration_s=30),
    }
    return organize.run_organize(
        cfg, assume_yes=True, extractor_factory=_factory(mapping), **kwargs
    )


def rows(cfg, sql):
    with closing(_index(cfg)) as conn:
        return [tuple(row) for row in conn.execute(sql)]


def first_dest(cfg):
    return Path(organize._strip(rows(cfg, "SELECT dest_path FROM files ORDER BY id")[0][0]))


def add_video(inbox):
    return _add(inbox, VIDEO, b"original video"), _add(inbox, SIDE, b"telemetry")


def test_inbox_upload_finishing_during_sidecar_copy_is_preserved(library, monkeypatch):
    cfg, inbox, root = library
    src, side = add_video(inbox)
    monkeypatch.setattr(organize, "_same_volume", lambda a, b: False)
    final_bytes = b"original video plus the last chunk"
    appended = False

    def finish_upload(name, phase, done, total):
        nonlocal appended
        if name == side.name and phase == "copying" and not appended:
            with src.open("ab") as stream:
                stream.write(b" plus the last chunk")
            appended = True

    report = run(cfg, byte_progress=finish_upload)
    assert appended and report.aborted and report.failures
    assert src.read_bytes() == final_bytes and side.read_bytes() == b"telemetry"
    copies = [src, *root.rglob("*.MP4")]
    assert any(p.is_file() and p.read_bytes() == final_bytes for p in copies)
    earlier = next(root.rglob("*.MP4"))
    retry = run(cfg)
    assert retry.organized == 1 and retry.warnings
    assert first_dest(cfg).read_bytes() == final_bytes
    assert earlier.read_bytes() == b"original video"
    assert first_dest(cfg).with_suffix(".SRT").read_bytes() == b"telemetry"
    assert not src.exists() and not side.exists()
    assert undo.run_undo(cfg).restored == 2
    assert src.read_bytes() == final_bytes


@pytest.mark.parametrize("change", ["missing", "replaced", "unchanged"])
def test_retry_preserves_at_least_one_valid_copy(library, monkeypatch, change):
    cfg, inbox, root = library
    src, side = add_video(inbox)
    monkeypatch.setattr(organize, "_same_volume", lambda a, b: False)
    real = move_engine.copy_and_verify

    def fail_sidecar(conn, batch, sp, dp, **kwargs):
        if sp == side:
            return move_engine.MoveOutcome("failed", None, None, dp, "injected failure")
        return real(conn, batch, sp, dp, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(move_engine, "copy_and_verify", fail_sidecar)
        assert run(cfg).aborted and src.is_file()
    dest = next(root.rglob("*.MP4"))
    assert dest.read_bytes() == src.read_bytes()
    if change == "missing":
        dest.unlink()
    if change == "replaced":
        dest.write_bytes(b"foreign")
    report = run(cfg)
    copies = [src, *root.rglob("*.MP4")]
    assert any(p.is_file() and p.read_bytes() == b"original video" for p in copies)
    if change == "replaced":
        assert dest.read_bytes() == b"foreign"
        assert report.aborted and src.exists() and side.exists()
    else:
        assert not src.exists() and not side.exists()
        assert report.organized == 1 and organize.verify_library(cfg).ok == 2


@pytest.mark.parametrize("rename", [True, False], ids=["rename", "copy"])
def test_unindexed_destination_is_preserved(library, monkeypatch, rename):
    cfg, inbox, _ = library
    monkeypatch.setattr(organize, "_same_volume", lambda a, b: rename)
    src = _add(inbox, PHOTO, b"incoming")
    assert run(cfg).organized == 1
    dest = first_dest(cfg)
    assert undo.run_undo(cfg).restored == 1
    assert src.is_file() and not dest.exists()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"separate original")
    assert run(cfg).organized == 1
    assert dest.read_bytes() == b"separate original"
    assert first_dest(cfg).stem.endswith("_2") and first_dest(cfg).read_bytes() == b"incoming"


def test_undo_preserves_an_edited_library_copy(library):
    cfg, inbox, _ = library
    src = _add(inbox, PHOTO, b"original")
    assert run(cfg).organized == 1
    dest = first_dest(cfg)
    src.write_bytes(b"original")
    dest.write_bytes(b"edits")
    report = undo.run_undo(cfg)
    assert dest.is_file() and dest.read_bytes() == b"edits"
    assert report.conflicts or report.failures


def test_unavailable_library_preserves_catalog(library):
    cfg, inbox, root = library
    _add(inbox, PHOTO, b"one")
    add_video(inbox)
    assert run(cfg).organized == 2
    root.rename(root.with_name("disconnected"))
    try:
        rescan.run_rescan(cfg)
    except (OSError, ValueError):
        pass  # Refusal to scan an unavailable root is acceptable.
    assert len(rows(cfg, "SELECT id FROM files")) == 2
    assert len(rows(cfg, "SELECT id FROM moves")) == 3
    assert len(rows(cfg, "SELECT id FROM file_companions")) == 1


def test_changed_content_at_same_inbox_path_is_imported(library):
    cfg, inbox, root = library
    _add(inbox, PHOTO, b"first")
    assert run(cfg).organized == 1
    _add(inbox, PHOTO, b"second")
    verdict = diagnose.diagnose_inbox(cfg, extractor_factory=_factory({PHOTO: _md()}))
    assert verdict.counts == {diagnose.WOULD_ORGANIZE: 1}
    assert run(cfg, dry_run=True).organized == 1
    assert run(cfg).organized == 1
    assert len(rows(cfg, "SELECT id FROM files")) == 2
    assert {p.read_bytes() for p in root.rglob("*.JPG")} == {b"first", b"second"}


@pytest.mark.parametrize("rename", [True, False], ids=["rename", "copy"])
@pytest.mark.parametrize("srt_only", [False, True], ids=["fixed-gps", "gps-from-srt"])
def test_resume_retains_one_capture_and_its_sidecar(library, monkeypatch, rename, srt_only):
    cfg, inbox, _ = library
    if srt_only:
        src, side = inbox / VIDEO, inbox / SIDE
        copyfile(MEDIA / "h265_tiny.mp4", src)
        copyfile(MEDIA / "h265_tiny.SRT", side)
    else:
        src, side = add_video(inbox)

    def import_group():
        return organize.run_organize(cfg, assume_yes=True) if srt_only else run(cfg)

    monkeypatch.setattr(organize, "_same_volume", lambda a, b: rename)
    name = "rename_in_place" if rename else "commit_delete"
    real = getattr(move_engine, name)

    def stop_before_primary(*args, **kwargs):
        source = args[2] if rename else args[1]
        if source == src:
            raise RuntimeError("simulated stop after sidecar moved")
        return real(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(move_engine, name, stop_before_primary)
        with pytest.raises(RuntimeError, match="simulated stop"):
            import_group()
    assert src.exists() and not side.exists()
    assert rows(cfg, "SELECT companion_type FROM file_companions") == [("srt",)]
    before = rows(cfg, "SELECT id, batch_id, dest_path FROM files")
    if srt_only:
        # Pre-upgrade catalogs had no root identity. For a first interrupted
        # rename the already-moved sidecar is the only file in the library.
        with closing(_index(cfg)) as index:
            index.execute("DELETE FROM library_identity")
            index.commit()
        assert diagnose.diagnose_inbox(cfg).counts == {diagnose.WOULD_ORGANIZE: 1}
        assert organize.run_organize(cfg, dry_run=True).organized == 1
        if rename:
            dest_side = first_dest(cfg).with_suffix(".SRT")
            saved = dest_side.read_bytes()
            dest_side.write_bytes(b"not from this capture")
            with pytest.raises(ValueError, match="Cannot confirm"):
                import_group()
            dest_side.write_bytes(saved)
    assert import_group().organized == 1
    assert rows(cfg, "SELECT id, batch_id, dest_path FROM files") == before
    assert rows(cfg, "SELECT status FROM files") == [("organized",)]
    assert rows(cfg, "SELECT companion_type FROM file_companions") == [("srt",)]
    assert first_dest(cfg).is_file() and organize.verify_library(cfg).ok == 2
    with TestClient(api.create_app(cfg)) as client:
        features = client.get("/api/library").json()["features"]
        assert len(features) == 1 and features[0]["properties"]["has_track"] is True
        if srt_only:
            assert client.get(f"/api/track/{before[0][0]}").json()["points"]
    assert undo.run_undo(cfg).restored == 2
    assert src.is_file() and side.is_file()
    assert rows(cfg, "SELECT id FROM files") == rows(cfg, "SELECT id FROM moves") == []


def test_accepted_repair_can_be_verified_and_assigned(library):
    cfg, inbox, _ = library
    _add(inbox, VIDEO, b"broken mp4")
    metadata = _md(media_type="video", lat=None, lon=None, gps_source="none")
    result = organize.run_organize(
        cfg, assume_yes=True, extractor_factory=_factory({VIDEO: metadata})
    )
    assert result.quarantined == 1
    fid, name = rows(cfg, "SELECT id, filename FROM files")[0]
    # Supply a valid output at the acceptance boundary. No untrunc installation needed.
    backups, fixes = repair._repair_dirs(cfg)
    work = repair._work_name(fid, name)
    copyfile(first_dest(cfg), backups / work)
    copyfile(MEDIA / "h264_tiny.mp4", fixes / work)
    assert organize.verify_library(cfg).ok == 1
    accepted = repair.accept_repair(cfg, fid)
    original = move_engine.sha256_file(backups / work)
    assert rows(cfg, "SELECT source_sha256, dest_sha256 FROM moves") == [
        (original, accepted["sha256"])
    ]
    assert repair.discard_repair(cfg, fid)["removed"] == []
    verify = organize.verify_library(cfg)
    assigned = setloc.assign_locations(cfg, [fid], 40.015, -105.27)
    assert (verify.ok, assigned.assigned) == (1, 1), (verify, assigned.failures)
    assert (backups / work).read_bytes() == b"broken mp4"
    assert organize.verify_library(cfg).ok == 1
    assert undo.run_undo(cfg).restored == 1
    assert (inbox / VIDEO).read_bytes() == (MEDIA / "h264_tiny.mp4").read_bytes()
    assert (backups / work).read_bytes() == b"broken mp4"


@pytest.mark.parametrize("target", ["source", "destination"])
def test_same_size_edit_with_unchanged_timestamp_stops_entire_group(library, monkeypatch, target):
    cfg, inbox, root = library
    src, side = add_video(inbox)
    monkeypatch.setattr(organize, "_same_volume", lambda *_: False)

    def edit(name, phase, *_):
        if name != side.name or phase != "copying":
            return
        file = src if target == "source" else next(root.rglob("*.MP4"))
        before = file.stat()
        changed = b"changed video!"
        assert len(changed) == before.st_size
        file.write_bytes(changed)
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))

    result = run(cfg, byte_progress=edit)
    assert result.aborted and result.failures
    assert side.exists() and src.exists()
    assert {src.read_bytes(), next(root.rglob("*.MP4")).read_bytes()} == {
        b"original video",
        b"changed video!",
    }
    assert rows(cfg, "SELECT id FROM files") == []


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_in_progress_upload_keeps_both_copies(tmp_path):
    original = tmp_path / VIDEO
    keep = tmp_path / "copy.mp4"
    original.write_bytes(b"stable")
    copyfile(original, keep)
    digest = move_engine.sha256_file(original)
    with original.open("ab"):
        with pytest.raises(OSError):
            file_ops.remove_verified(original, keep, digest)
    assert original.exists() and keep.exists()
    file_ops.remove_verified(original, keep, digest)
    assert not original.exists() and keep.read_bytes() == b"stable"


@pytest.mark.parametrize("rename", [True, False])
def test_late_collision_never_replaces_a_file(library, monkeypatch, rename):
    cfg, inbox, root = library
    src = _add(inbox, PHOTO, b"incoming")
    monkeypatch.setattr(organize, "_same_volume", lambda *_: rename)
    publish = file_ops.publish_new

    def late_writer(stage, dest):
        Path(dest).write_bytes(b"separate media")
        publish(stage, dest)

    monkeypatch.setattr(file_ops, "publish_new", late_writer)
    assert run(cfg).aborted
    assert src.read_bytes() == b"incoming"
    assert next(root.rglob("*.JPG")).read_bytes() == b"separate media"
    assert not list(root.rglob("*.partial"))


@pytest.mark.parametrize("rename", [True, False])
def test_foreign_companion_alone_suffixes_the_entire_group(library, monkeypatch, rename):
    cfg, inbox, _ = library
    monkeypatch.setattr(organize, "_same_volume", lambda *_: rename)
    add_video(inbox)
    assert run(cfg).organized == 1
    side = first_dest(cfg).with_suffix(".SRT")
    assert undo.run_undo(cfg).restored == 2
    side.write_bytes(b"someone else's sidecar")
    assert run(cfg).organized == 1
    assert side.read_bytes() == b"someone else's sidecar"
    assert first_dest(cfg).stem.endswith("_2")
    assert first_dest(cfg).with_suffix(".SRT").read_bytes() == b"telemetry"
    assert organize.verify_library(cfg).ok == 2


@pytest.mark.parametrize("rename", [True, False])
def test_reused_card_with_identical_sidecar_retains_separate_undo_batches(
    library, monkeypatch, rename
):
    cfg, inbox, root = library
    monkeypatch.setattr(organize, "_same_volume", lambda *_: rename)
    video, side = add_video(inbox)
    first = run(cfg)
    _add(inbox, VIDEO, b"another video")
    _add(inbox, SIDE, b"telemetry")
    second = run(cfg)
    assert first.organized == second.organized == 1
    assert first.batch_id != second.batch_id
    assert organize.verify_library(cfg).ok == 4
    assert len(list(root.rglob("*.SRT"))) == 2
    assert undo.run_undo(cfg).restored == 2
    assert video.read_bytes() == b"another video" and side.read_bytes() == b"telemetry"
    assert organize.verify_library(cfg).ok == 2
    assert rows(cfg, "SELECT DISTINCT batch_id FROM moves") == [(first.batch_id,)]


@pytest.mark.parametrize("edited", [".MP4", ".SRT"])
def test_undo_rejects_edited_destination_without_restoring_or_splitting_group(library, edited):
    cfg, inbox, _ = library
    src, side = add_video(inbox)
    assert run(cfg).organized == 1
    dest = first_dest(cfg)
    dest.with_suffix(edited).write_bytes(b"edited")
    result = undo.run_undo(cfg)
    assert result.conflicts and not result.restored
    assert dest.with_suffix(edited).read_bytes() == b"edited"
    assert dest.exists() and dest.with_suffix(".SRT").exists()
    assert not src.exists() and not side.exists()
    assert len(rows(cfg, "SELECT id FROM moves")) == 2


def test_undo_does_not_overwrite_an_arriving_upload_or_partial(library, monkeypatch):
    cfg, inbox, _ = library
    src = _add(inbox, PHOTO, b"original")
    assert run(cfg).organized == 1
    existing = src.with_suffix(".JPG.partial")
    existing.write_bytes(b"unrelated")
    publish = file_ops.publish_new

    def late_upload(stage, target):
        src.write_bytes(b"new upload")
        publish(stage, target)

    monkeypatch.setattr(file_ops, "publish_new", late_upload)
    assert undo.run_undo(cfg).conflicts
    assert src.read_bytes() == b"new upload"
    assert existing.read_bytes() == b"unrelated"
    assert first_dest(cfg).read_bytes() == b"original"
    assert organize.verify_library(cfg).ok == 1


@pytest.mark.parametrize(
    "loss", ["offline", "remapped", "denied", "after-first-prune", "reappeared", "late-return"]
)
def test_disconnection_or_race_rolls_back_the_entire_scan(library, monkeypatch, loss):
    cfg, inbox, root = library
    _add(inbox, PHOTO, b"one")
    add_video(inbox)
    assert run(cfg).organized == 2
    data = rows(cfg, "SELECT id, dest_path FROM files ORDER BY id")
    victim = Path(organize._strip(data[0][1]))
    victim.unlink()
    other = Path(organize._strip(data[1][1]))
    original_lookup = file_ops.lookup
    original_prune = rescan.prune_capture

    def disconnect():
        root.rename(root.with_name("disconnected"))
        if loss == "remapped":
            root.mkdir()

    def prune(*args, **kwargs):
        original_prune(*args, **kwargs)
        if loss == "after-first-prune":
            disconnect()
        elif loss == "late-return":
            victim.write_bytes(b"back during prune")

    def inaccessible(path):
        if loss == "denied" and Path(path) == other:
            raise PermissionError("share lost")
        return original_lookup(path)

    def scanning(text):
        if other.name in text:
            if loss in ("offline", "remapped"):
                disconnect()
            elif loss == "reappeared":
                victim.write_bytes(b"restored")

    monkeypatch.setattr(file_ops, "lookup", inaccessible)
    monkeypatch.setattr(rescan, "prune_capture", prune)
    with pytest.raises((OSError, ValueError)):
        rescan.run_rescan(cfg, progress=scanning)
    assert rows(cfg, "SELECT id, dest_path FROM files ORDER BY id") == data
    for table, count in [("moves", 3), ("file_companions", 1), ("codec_stats", 1)]:
        assert rows(cfg, f"SELECT COUNT(*) FROM {table}") == [(count,)]


def test_unbound_legacy_catalog_requires_a_real_match(library):
    cfg, inbox, root = library
    _add(inbox, PHOTO, b"one")
    add_video(inbox)
    assert run(cfg).organized == 2
    with closing(_index(cfg)) as index:
        index.execute("DELETE FROM library_identity")
        index.commit()
    root.rename(root.with_name("offline"))
    root.mkdir()
    with pytest.raises(ValueError, match="Cannot confirm"):
        rescan.run_rescan(cfg)
    assert len(rows(cfg, "SELECT id FROM files")) == 2
    root.rmdir()
    root.with_name("offline").rename(root)
    assert rescan.run_rescan(cfg).kept == 2
    assert len(rows(cfg, "SELECT * FROM library_identity")) == 1


def test_rescan_cannot_discard_an_incomplete_rename(library, monkeypatch):
    cfg, inbox, _ = library
    add_video(inbox)
    monkeypatch.setattr(organize, "_same_volume", lambda *_: True)
    with monkeypatch.context() as patch:
        patch.setattr(
            move_engine,
            "rename_in_place",
            lambda *a, **kw: move_engine.MoveOutcome("failed", None, None, "", "busy"),
        )
        assert run(cfg).aborted
    assert rescan.run_rescan(cfg).pruned == 0
    assert len(rows(cfg, "SELECT id FROM moves")) == 2
    assert run(cfg).organized == 1
    assert organize.verify_library(cfg).ok == 2


def _stage_repair(cfg, inbox):
    _add(inbox, VIDEO, b"broken mp4")
    assert run(cfg).organized == 1
    fid, name = rows(cfg, "SELECT id, filename FROM files")[0]
    backups, fixes = repair._repair_dirs(cfg)
    work = repair._work_name(fid, name)
    copyfile(first_dest(cfg), backups / work)
    copyfile(MEDIA / "h264_tiny.mp4", fixes / work)
    return fid, backups / work, fixes / work


@pytest.mark.parametrize("crash", ["before_publish", "after_publish"])
def test_repair_acceptance_recovery(library, monkeypatch, crash):
    cfg, inbox, _ = library
    fid, backup, fixed = _stage_repair(cfg, inbox)
    accepted_bytes = fixed.read_bytes()

    def stop(*args, **kwargs):
        raise RuntimeError("process stopped")

    with monkeypatch.context() as patch:
        if crash == "before_publish":
            patch.setattr(file_ops, "publish_new", stop)
        else:
            patch.setattr(repair.repair_log, "finish", stop)
        with pytest.raises(RuntimeError, match="stopped"):
            repair.accept_repair(cfg, fid)
    assert rescan.run_rescan(cfg).pruned == 0
    if crash == "before_publish":
        assert organize.verify_library(cfg).incomplete
        assert undo.run_undo(cfg).failures
        with pytest.raises(ValueError, match="interrupted"):
            repair.discard_repair(cfg, fid)
        with pytest.raises(ValueError, match="interrupted"):
            repair.delete_broken(cfg, fid)
        with pytest.raises(ValueError, match="interrupted"):
            repair.run_repair(cfg, fid, fid, runner=lambda *_: pytest.fail("pending acceptance"))
        assert fixed.read_bytes() == accepted_bytes and backup.read_bytes() == b"broken mp4"
        repair.accept_repair(cfg, fid)
    assert organize.verify_library(cfg).ok == 1
    assert first_dest(cfg).read_bytes() == accepted_bytes
    assert rows(cfg, "SELECT * FROM repair_pending") == []
    assert backup.read_bytes() == b"broken mp4"


@pytest.mark.parametrize("change", ["backup", "original"])
def test_repair_refuses_changed_original_or_corrupt_backup(library, change):
    cfg, inbox, _ = library
    fid, backup, fixed = _stage_repair(cfg, inbox)
    target = backup if change == "backup" else first_dest(cfg)
    target.write_bytes(b"edited mp4")
    with pytest.raises(ValueError, match="changed"):
        repair.accept_repair(cfg, fid)
    assert fixed.exists() and first_dest(cfg).exists() and backup.exists()
    assert target.read_bytes() == b"edited mp4"


def test_legacy_repair_needs_both_hashes_before_updating_a_move(library):
    cfg, inbox, _ = library
    _, backup, fixed = _stage_repair(cfg, inbox)
    digest = move_engine.sha256_file(fixed)
    os.replace(fixed, first_dest(cfg))
    with closing(_index(cfg)) as index:
        index.execute("UPDATE files SET sha256=?", (digest,))
        index.commit()
    backup.write_bytes(b"corrupted")
    assert organize.verify_library(cfg).mismatched
    backup.write_bytes(b"broken mp4")
    assert organize.verify_library(cfg).ok == 1
    assert rows(cfg, "SELECT dest_sha256 FROM moves") == [(digest,)]


def test_verification_reports_missing_links_even_with_two_valid_hashes(library):
    cfg, inbox, _ = library
    add_video(inbox)
    assert run(cfg).organized == 1
    assert organize.verify_library(cfg).incomplete == []
    with closing(_index(cfg)) as index:
        index.execute("DELETE FROM file_companions")
        index.commit()
    verification = organize.verify_library(cfg)
    assert verification.ok == 2
    assert verification.incomplete == [str(first_dest(cfg).with_suffix(".SRT"))]


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_same_volume_rename_blocks_writers_until_all_members_moved(library, monkeypatch):
    cfg, inbox, _ = library
    src, side = add_video(inbox)
    publish = file_ops.publish_new
    attempts = []

    def upload_during_rename(source, destination):
        if Path(source) == side:
            with pytest.raises(PermissionError):
                with src.open("ab") as writer:
                    writer.write(b"late upload")
            attempts.append(src)
        publish(source, destination)

    monkeypatch.setattr(file_ops, "publish_new", upload_during_rename)
    result = run(cfg)
    assert attempts == [src] and result.organized == 1
    assert first_dest(cfg).read_bytes() == b"original video"
    assert organize.verify_library(cfg).ok == 2


@pytest.mark.skipif(os.name != "posix", reason="POSIX fallback when renameat2 is unavailable")
def test_exclusive_link_publish_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(file_ops, "_renameat2", None)
    source, dest = tmp_path / "incoming", tmp_path / "destination"
    source.write_bytes(b"incoming")
    dest.write_bytes(b"arrived first")
    with pytest.raises(FileExistsError):
        file_ops.publish_new(source, dest)
    assert source.read_bytes() == b"incoming" and dest.read_bytes() == b"arrived first"
    target = tmp_path / "free"
    file_ops.publish_new(source, target)
    assert not source.exists() and target.read_bytes() == b"incoming"


def test_changed_sidecar_after_interrupted_copy_retries_both_files(library, monkeypatch):
    cfg, inbox, root = library
    video, side = add_video(inbox)
    monkeypatch.setattr(organize, "_same_volume", lambda *_: False)

    def finish_sidecar(name, phase, done, total):
        if name == side.name and phase == "verifying":
            side.write_bytes(b"telemetry plus final sample")

    assert run(cfg, byte_progress=finish_sidecar).aborted
    early = next(root.rglob("*.MP4"))
    assert early.read_bytes() == video.read_bytes() == b"original video"
    assert side.read_bytes() == b"telemetry plus final sample"
    retry = run(cfg)
    assert retry.organized == 1 and retry.warnings
    assert first_dest(cfg) != early and early.exists()
    assert first_dest(cfg).with_suffix(".SRT").read_bytes() == b"telemetry plus final sample"
    assert organize.verify_library(cfg).ok == 2
    assert undo.run_undo(cfg).restored == 2
    assert early.exists() and video.exists() and side.exists()
    assert undo.run_undo(cfg).nothing_to_undo


def test_missing_companion_log_blocks_undo_without_splitting_capture(library):
    cfg, inbox, _ = library
    video, side = add_video(inbox)
    assert run(cfg).organized == 1
    with closing(_index(cfg)) as index:
        index.execute("DELETE FROM moves WHERE file_id IS NULL")
        index.commit()
    result = undo.run_undo(cfg)
    assert result.failures and not result.restored
    assert not video.exists() and not side.exists()
    assert first_dest(cfg).is_file() and first_dest(cfg).with_suffix(".SRT").is_file()
    assert len(rows(cfg, "SELECT id FROM file_companions")) == 1
    assert organize.verify_library(cfg).incomplete


def test_rescan_requires_a_real_match_if_share_lacks_identity(library, monkeypatch):
    cfg, inbox, _ = library
    _add(inbox, PHOTO, b"one")
    identity = rescan.library_guard._identity
    monkeypatch.setattr(
        rescan.library_guard, "_identity", lambda root: (identity(root)[0], "0", "0")
    )
    assert run(cfg).organized == 1
    first_dest(cfg).unlink()
    with pytest.raises(OSError, match="Cannot prove"):
        rescan.run_rescan(cfg)
    assert len(rows(cfg, "SELECT id FROM files")) == len(rows(cfg, "SELECT id FROM moves")) == 1


def _quarantined_pair(cfg, inbox, *, valid=False):
    video, side = add_video(inbox)
    if valid:
        copyfile(MEDIA / "h264_tiny.mp4", video)
    md = _md(media_type="video", lat=None, lon=None, gps_source="none")
    result = organize.run_organize(cfg, assume_yes=True, extractor_factory=_factory({VIDEO: md}))
    assert result.quarantined == 1 and result.companions == 1
    dest = first_dest(cfg)
    return rows(cfg, "SELECT id FROM files")[0][0], dest, dest.with_suffix(side.suffix)


@pytest.mark.parametrize("failure", ["missing", "timeout", "permission", "ambiguous"])
def test_inconclusive_probe_never_authorizes_delete(library, monkeypatch, failure):
    import subprocess

    cfg, inbox, _ = library
    fid, video, side = _quarantined_pair(cfg, inbox, valid=True)
    original = video.read_bytes()
    assert repair.probe_file(video).ok

    def unavailable(*args, **kwargs):
        if failure == "missing":
            raise FileNotFoundError("ffprobe unavailable")
        if failure == "timeout":
            raise subprocess.TimeoutExpired("ffprobe", 5)
        if failure == "permission":
            return subprocess.CompletedProcess(
                args, 1, '{"error":{"code":-13}}', "Permission denied"
            )
        return subprocess.CompletedProcess(args, 1, "", "Unknown tool failure")

    with monkeypatch.context() as patch:
        patch.setattr(repair.subprocess, "run", unavailable)
        report = repair.scan_broken(cfg)
        assert report.checked == 1 and report.items[0].status == "unverified"
        with pytest.raises(ValueError, match="Could not verify"):
            repair.delete_broken(cfg, fid)
    assert video.read_bytes() == original and side.read_bytes() == b"telemetry"
    assert repair.probe_file(video).ok and organize.verify_library(cfg).ok == 2


def test_missing_repair_entry_never_deletes_surviving_companion(library):
    cfg, inbox, _ = library
    fid, video, side = _quarantined_pair(cfg, inbox)
    video.unlink()
    result = repair.delete_broken(cfg, fid, expected_status="missing")
    assert result["deleted"] == [] and side.read_bytes() == b"telemetry"
    assert rows(cfg, "SELECT id FROM files") == []


def test_confirmed_bad_video_can_be_deleted_after_real_probe(library):
    cfg, inbox, _ = library
    fid, video, side = _quarantined_pair(cfg, inbox)
    result = repair.scan_broken(cfg)
    status = result.items[0].status
    assert status in ("no-moov", "decode-error")
    response = repair.delete_broken(cfg, fid, expected_status=status)
    assert set(response["deleted"]) == {video.name, side.name}
    assert not video.exists() and not side.exists()
    assert rows(cfg, "SELECT id FROM files") == []


@pytest.mark.parametrize("changed", ["primary", "sidecar", "during-probe", "unfinished"])
def test_repair_delete_rechecks_entire_capture(library, changed):
    cfg, inbox, _ = library
    fid, video, side = _quarantined_pair(cfg, inbox)
    if changed == "primary":
        video.write_bytes(b"edited but still undecodable")
    elif changed == "sidecar":
        side.write_bytes(b"new telemetry")
    elif changed == "unfinished":
        with closing(_index(cfg)) as index:
            index.execute("UPDATE moves SET status='copy_verified' WHERE file_id=?", (fid,))
            index.commit()

    def probe(path):
        result = repair.probe_file(path)
        if changed == "during-probe":
            copyfile(MEDIA / "h264_tiny.mp4", video)
        return result

    with pytest.raises((ValueError, file_ops.MediaConflict)):
        repair.delete_broken(cfg, fid, probe_fn=probe)
    assert video.exists() and side.exists()
    if changed == "during-probe":
        assert repair.probe_file(video).ok
    assert len(rows(cfg, "SELECT id FROM moves")) == 2
    assert rows(cfg, "SELECT id FROM files") == [(fid,)]


def test_stale_remove_entry_request_cannot_delete_reappearing_video(library):
    cfg, inbox, _ = library
    fid, video, side = _quarantined_pair(cfg, inbox)
    with TestClient(api.create_app(cfg)) as client:
        result = client.post(
            "/api/repair/delete", json={"file_id": fid, "expected_status": "missing"}
        )
        assert result.status_code == 409 and "scan" in result.json()["detail"]["message"].lower()
    assert video.exists() and side.exists()
    assert organize.verify_library(cfg).ok == 2
