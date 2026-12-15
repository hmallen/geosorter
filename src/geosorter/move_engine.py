"""Logged, resumable transfers of originals and their companion files.

A move belongs to a particular source, digest and destination. A previous
verification is a recovery hint. The destructive step checks both copies again.
"""

from __future__ import annotations

import errno
import hashlib
import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from . import file_ops, pathing


def sha256_file(
    path: str | Path, *, chunk: int = 1 << 20, on_bytes: Callable[[int], None] | None = None
) -> str:
    """Return the SHA-256 hex digest of a file, read in streaming chunks.

    ``on_bytes``, if given, is called after each chunk with the cumulative number
    of bytes read so far — a progress hook for the slow-network case where hashing
    a multi-GB file is itself a long operation.
    """
    h = hashlib.sha256()
    copied = 0
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
            copied += len(block)
            if on_bytes is not None:
                on_bytes(copied)
    return h.hexdigest()


def _copy_file(
    src: str | Path,
    dst: str,
    *,
    chunk: int = 1 << 20,
    on_bytes: Callable[[int], None] | None = None,
) -> None:
    """Stream-copy ``src`` → ``dst`` in chunks, reporting cumulative bytes.

    Replaces ``shutil.copyfile`` so a long copy over a slow drive can surface live
    progress via ``on_bytes`` (called after each chunk with bytes written so far).
    """
    copied = 0
    with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
        for block in iter(lambda: fsrc.read(chunk), b""):
            fdst.write(block)
            copied += len(block)
            if on_bytes is not None:
                on_bytes(copied)


@dataclass(frozen=True)
class MoveOutcome:
    """Result of one :func:`copy_and_verify` call."""

    status: str  # 'copy_verified' | 'source_deleted' | 'failed' | 'skipped'
    source_sha256: str | None
    dest_sha256: str | None
    dest_path: str
    error: str | None = None


# Drop the Windows long-path prefix for ``os.path`` string work. The os/shutil
# calls accept the prefixed form directly, but ``os.path`` manipulation is
# clearer without it; the prefixed string is what we store. Shared UNC-aware
# implementation lives in pathing.
_strip_prefix = pathing.strip_long_prefix


def is_already_moved(conn: sqlite3.Connection, source_path: str | Path) -> bool:
    """A recycled filename alone does not identify the previous capture."""
    rows = conn.execute(
        "SELECT source_sha256 FROM moves WHERE source_path=? AND status='source_deleted'",
        (str(source_path),),
    ).fetchall()
    if not rows:
        return False
    if file_ops.lookup(source_path) is None:
        return True
    digest = file_ops.stable_hash(source_path)
    return any(row[0] == digest for row in rows)


def _previous(conn, source, digest, dest):
    """Find this transfer and reject a claim on somebody else's destination."""
    occupied = conn.execute(
        "SELECT source_path FROM moves WHERE dest_path=? "
        "AND (source_path<>? OR source_sha256<>?) "
        "AND status IN ('copy_verified','source_deleted') LIMIT 1",
        (dest, str(source), digest),
    ).fetchone()
    if occupied:
        raise file_ops.MediaConflict(
            f"destination already filed from a different source: {occupied[0]}"
        )
    row = conn.execute(
        "SELECT id, status, dest_path, dest_sha256 FROM moves "
        "WHERE source_path=? AND source_sha256=? AND status<>'aborted' "
        "AND (dest_path=? OR status<>'source_deleted') "
        "ORDER BY id DESC LIMIT 1",
        (str(source), digest, dest),
    ).fetchone()
    if row and row[2] != dest:
        raise file_ops.MediaConflict(f"Unfinished move has a different destination: {row[2]}")
    return row


def record_pending(conn, batch_id, source_path, dest_path, source_sha256) -> int:
    """Durably record the intended path before a transfer starts."""
    row = _previous(conn, source_path, source_sha256, dest_path)
    if row:
        return row[0]
    cur = conn.execute(
        "INSERT INTO moves(batch_id, source_path, dest_path, source_sha256, status, started_at, partial_path) "
        "VALUES (?,?,?,?, 'pending', datetime('now'), '')",
        (batch_id, str(source_path), dest_path, source_sha256),
    )
    conn.commit()
    return cur.lastrowid


def _finish(conn, move_id, status, digest, dest, *, actual=None, error=None):
    if status in ("copy_verified", "source_deleted"):
        actual = digest
    conn.execute(
        "UPDATE moves SET status=?, dest_sha256=?, partial_path=NULL, "
        "completed_at=datetime('now') WHERE id=?",
        (status, actual, move_id),
    )
    conn.commit()
    return MoveOutcome(status, digest, actual, dest, error)


def copy_and_verify(
    conn: sqlite3.Connection,
    batch_id: str,
    source_path: str | Path,
    dest_path: str,
    *,
    source_sha256: str | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    retry_attempts: int = 1,
    retry_backoff_s: float = 0.0,
) -> MoveOutcome:
    """Stage, verify, and publish without replacement. Never remove the source."""
    source = Path(source_path)
    before = file_ops.stamp(source)
    total = before[2]

    def emit(phase):
        return (lambda done: progress(phase, done, total)) if progress else None

    digest = source_sha256 or sha256_file(source, on_bytes=emit("hashing"))
    final = _strip_prefix(dest_path)
    try:
        row = _previous(conn, source, digest, dest_path)
        if row and row[1] == "source_deleted":
            return MoveOutcome("skipped", digest, row[3], dest_path)
        if file_ops.lookup(final) is not None:
            # A crash can occur between publication and the status commit.
            if row and row[1] in ("pending", "copy_verified"):
                file_ops.stamp(final)
                if sha256_file(final, on_bytes=emit("verifying")) == digest:
                    return _finish(conn, row[0], "copy_verified", digest, dest_path)
            raise file_ops.MediaConflict(f"Destination occupied or changed: {final}")
        move_id = record_pending(conn, batch_id, source, dest_path, digest)
    except OSError as exc:
        return MoveOutcome("failed", digest, None, dest_path, str(exc))

    # A verified copy may have disappeared between runs. Recopy it from the
    # still-present source and retain the original move id and batch.
    for attempt in range(max(1, retry_attempts)):
        try:
            with file_ops.staging_file(final) as partial:
                conn.execute(
                    "UPDATE moves SET status='pending', partial_path=?, dest_sha256=NULL WHERE id=?",
                    (partial, move_id),
                )
                conn.commit()
                _copy_file(str(source), partial, on_bytes=emit("copying"))
                actual = sha256_file(partial, on_bytes=emit("verifying"))
                if actual != digest:
                    return _finish(
                        conn,
                        move_id,
                        "failed",
                        digest,
                        dest_path,
                        actual=actual,
                        error="verify mismatch",
                    )
                if file_ops.stamp(source) != before:
                    raise file_ops.MediaConflict(f"Source changed during copy: {source}")
                file_ops.publish_new(partial, final)
            return _finish(conn, move_id, "copy_verified", digest, dest_path)
        except OSError as exc:
            if (
                isinstance(exc, (FileExistsError, file_ops.MediaConflict))
                or exc.errno == errno.ENOSPC
                or attempt + 1 >= retry_attempts
            ):
                return _finish(conn, move_id, "failed", digest, dest_path, error=str(exc))
            time.sleep(retry_backoff_s * 2**attempt)


def rename_in_place(
    conn: sqlite3.Connection,
    batch_id: str,
    source_path: str | Path,
    dest_path: str,
    *,
    source_sha256: str | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    prepared: file_ops.VerifiedFile | None = None,
) -> MoveOutcome:
    """Move a same-volume file without replacing an occupied path."""
    source = Path(source_path)
    final = _strip_prefix(dest_path)
    digest = source_sha256
    move_id = None
    try:
        if file_ops.lookup(source) is None:
            row = conn.execute(
                "SELECT id, status, source_sha256 FROM moves "
                "WHERE source_path=? AND dest_path=? ORDER BY id DESC LIMIT 1",
                (str(source), dest_path),
            ).fetchone()
            if row is None or (digest and row[2] != digest):
                raise file_ops.MediaConflict(f"Missing source without matching move: {source}")
            digest = row[2]
            if file_ops.stable_hash(final) != digest:
                raise file_ops.MediaConflict(f"Destination changed: {final}")
            if row[1] == "source_deleted":
                return MoveOutcome("skipped", digest, digest, dest_path)
            return _finish(conn, row[0], "source_deleted", digest, dest_path)

        tick = (lambda done, total: progress("hashing", done, total)) if progress else None
        guard = (
            nullcontext(prepared)
            if prepared
            else file_ops.verified_file(source, renaming=True, progress=tick)
        )
        with guard as verified:
            digest = digest or verified.digest
            verified.check(source, digest)
            row = _previous(conn, source, digest, dest_path)
            if row and row[1] == "source_deleted":
                return MoveOutcome("skipped", digest, row[3], dest_path)
            move_id = record_pending(conn, batch_id, source, dest_path, digest)
            os.makedirs(os.path.dirname(final), exist_ok=True)
            verified.check(source, digest)
            file_ops.publish_new(source, final)
    except OSError as exc:
        if move_id is None:
            return MoveOutcome("failed", digest, None, dest_path, str(exc))
        return _finish(conn, move_id, "failed", digest, dest_path, error=str(exc))
    return _finish(conn, move_id, "source_deleted", digest, dest_path)


def commit_delete(
    conn: sqlite3.Connection, source_path: str | Path, source_sha256: str, *, prepared=None
) -> None:
    """Remove only the current verified source, keeping a verified copy on disk."""
    row = conn.execute(
        "SELECT id, status, dest_path, dest_sha256 FROM moves "
        "WHERE source_path=? AND source_sha256=? AND status<>'aborted' "
        "ORDER BY (status <> 'source_deleted') DESC, id DESC LIMIT 1",
        (str(source_path), source_sha256),
    ).fetchone()
    if row is not None and row[1] == "source_deleted":
        return
    if row is None or row[1] != "copy_verified" or row[3] != source_sha256:
        raise file_ops.MediaConflict(f"No verified move for {source_path}")
    dest = _strip_prefix(row[2])
    if prepared is not None:
        prepared(source_path, dest, source_sha256)
    elif file_ops.lookup(source_path) is not None:
        file_ops.remove_verified(source_path, dest, source_sha256)
    elif file_ops.stable_hash(dest) != source_sha256:
        raise file_ops.MediaConflict(f"Destination changed: {dest}")
    _finish(conn, row[0], "source_deleted", source_sha256, row[2])


def discard_staging(dest_path: str, partial_path: str | None) -> None:
    """Remove only a recorded staging sibling, never a similarly named original."""
    if not partial_path:
        return
    stage = Path(partial_path)
    if (
        stage.parent == Path(_strip_prefix(dest_path)).absolute().parent
        and stage.name.startswith(".geosorter-")
        and stage.name.endswith(".partial")
    ):
        stage.unlink(missing_ok=True)
