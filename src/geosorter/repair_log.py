"""Keep the original import digest and the accepted library digest distinct."""

from pathlib import Path

from . import file_ops, library_guard, pathing


def finish(index, file_id):
    """Commit both catalog hashes and retire the recoverable swap intent together."""
    dest, sha, codec, width, height, duration = index.execute(
        "SELECT dest_path, accepted_sha, codec, width, height, duration_s "
        "FROM repair_pending WHERE file_id=?",
        (file_id,),
    ).fetchone()
    with index:
        changed = index.execute(
            "UPDATE files SET sha256=?, codec=?, width=?, height=?, duration_s=?, "
            "no_gps_hidden=0 WHERE id=? AND dest_path=?",
            (sha, codec, width, height, duration, file_id, dest),
        )
        if changed.rowcount != 1:
            raise ValueError("Capture moved during repair. The backup was preserved.")
        index.execute(
            "UPDATE moves SET dest_sha256=? WHERE file_id=? AND dest_path=? "
            "AND status='source_deleted'",
            (sha, file_id, dest),
        )
        index.execute("DELETE FROM repair_pending WHERE file_id=?", (file_id,))


def reconcile(index, root):
    """Recover a completed swap, or a pre-v8 acceptance with physical proof.

    Never bless a disk edit. Both the old backup and the current destination
    must match independently recorded hashes before the move log can change.
    """
    if root is None:
        return
    rows = index.execute(
        "SELECT f.id, f.filename, f.dest_path, p.original_sha, p.accepted_sha, NULL "
        "FROM repair_pending p JOIN files f ON f.id=p.file_id AND f.dest_path=p.dest_path "
        "UNION ALL "
        "SELECT f.id, f.filename, f.dest_path, m.source_sha256, f.sha256, m.id "
        "FROM files f JOIN moves m ON f.id=m.file_id AND f.dest_path=m.dest_path "
        "WHERE m.status='source_deleted' AND m.dest_sha256=m.source_sha256 "
        "AND f.sha256<>m.dest_sha256"
    ).fetchall()
    if rows:
        library_guard.check_bound(index, root)
    for fid, filename, dest, original, accepted, move_id in rows:
        backup = Path(root) / "_repair" / "backups" / f"{fid}_{filename}"
        path = pathing.strip_long_prefix(dest)
        if (
            file_ops.lookup(backup) is None
            or file_ops.lookup(path) is None
            or file_ops.stable_hash(backup) != original
            or file_ops.stable_hash(path) != accepted
        ):
            continue
        if move_id is None:
            finish(index, fid)
        else:
            with index:
                index.execute(
                    "UPDATE moves SET dest_sha256=? WHERE id=? AND file_id=? "
                    "AND dest_path=? AND dest_sha256=?",
                    (accepted, move_id, fid, dest, original),
                )
