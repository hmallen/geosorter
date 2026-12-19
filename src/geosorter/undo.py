r"""Undo the most recent ``organize`` batch (Phase 2 / B8).

``organize`` files each capture into the library and deletes the inbox source
(auto-delete, D14); every step is logged in the ``moves`` table with the original
``source_path`` and the verified ``source_sha256``. This module reverses the most
recent batch: it moves each library file back to its original inbox path with the
same crash-safe copy -> verify -> delete discipline as the forward
:mod:`geosorter.move_engine` (never ``os.rename`` -- ``library_root`` may be a
different volume), then removes the batch's ``files`` / ``file_companions`` /
``moves`` / ``codec_stats`` rows.

Idempotency comes from **disk state**, not a new ``moves`` status: a re-run after a
crash inspects what is already on disk (is the library copy still there? is the
source already restored with the expected hash?) and resumes from there. A source
path that has since been re-occupied by *different* content is never clobbered --
it is skipped and recorded in :attr:`UndoReport.conflicts`.

An accepted repair changes the verified destination hash. Undo returns those
accepted bytes to the inbox and leaves the separate original backup intact.
The recovery records for a capture are retired together, only when all its
files are safely restored.
"""

from __future__ import annotations

import shutil
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from . import db, file_ops, library_guard, move_engine, pathing, repair_log


@dataclass
class UndoReport:
    """Outcome of one :func:`run_undo` call."""

    batch_id: str | None = None
    restored: int = 0
    conflicts: list[str] = field(
        default_factory=list
    )  # either copy is different from the verified file
    failures: list[str] = field(default_factory=list)  # reverse-copy verify failures (row kept)
    missing: int = 0  # library copy gone, cannot reverse
    cancelled: bool = False
    nothing_to_undo: bool = False


# Shared long-path prefix handling (single UNC-aware implementation).
_strip = pathing.strip_long_prefix


def latest_batch_id(index) -> str | None:
    """The most recent reversible batch. Superseded uploads are audit records only."""
    row = index.execute(
        "SELECT batch_id FROM moves WHERE status<>'aborted' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def run_undo(cfg, *, batch_id=None, progress=None, cancel=None) -> UndoReport:
    """Reverse a batch's moves, restoring each file to its original inbox path.

    Targets the most recent batch when ``batch_id`` is ``None``. ``progress`` is a
    one-arg callback invoked per file (mirrors :func:`geosorter.organize.run_organize`).
    ``cancel`` is a no-arg predicate polled **between** captures; when it returns True
    the run stops with ``report.cancelled`` set, leaving the remaining rows in place
    so a later run resumes cleanly.
    """
    index = db.connect(cfg.index_db_path)
    db.init_index_schema(index)
    try:
        library_guard.check_bound(index, cfg.library_root)
        repair_log.reconcile(index, cfg.library_root)
        target = batch_id or latest_batch_id(index)
        report = UndoReport(batch_id=target)
        if target is None:
            report.nothing_to_undo = True
            return report

        # Use linked destinations to keep a primary and its companions together.
        # Standalone moves (e.g. catalog backups) each form their own group.
        rows = index.execute(
            "SELECT m.id, m.file_id, m.source_path, m.dest_path, m.source_sha256, "
            "m.status, m.dest_sha256, m.partial_path, c.primary_file_id "
            "FROM moves m LEFT JOIN file_companions c ON c.dest_path=m.dest_path "
            "WHERE m.batch_id=? AND m.status<>'aborted' ORDER BY m.id",
            (target,),
        ).fetchall()
        if not rows:
            report.nothing_to_undo = True
            return report
        groups = {}
        for row in rows:
            groups.setdefault(row[1] or row[8] or -row[0], []).append(row)

        for group in groups.values():
            if cancel is not None and cancel():
                report.cancelled = True
                break
            try:
                _reverse_group(index, group, report, progress, cfg.library_root)
            except (file_ops.MediaConflict, FileExistsError) as err:
                report.conflicts.append(str(err))
            except OSError as err:
                report.failures.append(str(err))

        # Drop the per-batch codec tally once nothing of the batch remains on disk
        # or in the index (a clean, complete undo).
        if not report.cancelled:
            remaining_moves = index.execute(
                "SELECT 1 FROM moves WHERE batch_id=? AND status<>'aborted' LIMIT 1", (target,)
            ).fetchone()
            remaining_files = index.execute(
                "SELECT 1 FROM files WHERE batch_id=? LIMIT 1", (target,)
            ).fetchone()
            if remaining_moves is None and remaining_files is None:
                index.execute("DELETE FROM codec_stats WHERE batch_id=?", (target,))
                index.commit()
        return report
    finally:
        index.close()


def _reverse_group(index, rows, report: UndoReport, progress, root) -> None:
    """Restore all inbox copies before removing any library copy or log row."""
    fid = rows[0][1] or rows[0][8]
    if fid is not None:
        if index.execute("SELECT 1 FROM repair_pending WHERE file_id=?", (fid,)).fetchone():
            report.failures.append("Finish the interrupted repair before undoing this capture.")
            return
        expected = index.execute(
            "SELECT dest_path FROM files WHERE id=? UNION ALL "
            "SELECT dest_path FROM file_companions WHERE primary_file_id=?",
            (fid, fid),
        ).fetchall()
        if sorted(path for (path,) in expected) != sorted(row[3] for row in rows):
            report.failures.append(
                f"Capture {fid} has incomplete move records. Check verify-library."
            )
            return
    removals = []
    to_restore = []
    restored = 0
    for row in rows:
        _, _, source_path, dest_path, source_sha, status, dest_sha, partial, _ = row
        src, dest = Path(source_path), Path(_strip(dest_path))
        if progress is not None:
            progress(f"  {dest.name}")

        verified = status in ("source_deleted", "copy_verified")
        digest = (dest_sha or source_sha) if verified else source_sha
        has_src = file_ops.lookup(src) is not None
        has_dest = file_ops.lookup(dest) is not None
        if has_src and file_ops.stable_hash(src) != digest:
            report.conflicts.append(str(src))
            return
        if not verified:
            move_engine.discard_staging(dest_path, partial)
            # A failed publish never owned an occupied destination. A pending
            # rename may have succeeded immediately before a crash, however.
            if has_src:
                continue
            if status != "pending":
                report.missing += 1
                return
        if not has_dest:
            if not has_src:
                report.missing += 1
                return
        else:
            if file_ops.stable_hash(dest) != digest:
                report.conflicts.append(str(dest))
                return
            if not has_src:
                to_restore.append((dest, src, digest))
            removals.append((dest, src, digest))
        restored += 1

    # Preflight every member before creating inbox files. An edited sidecar
    # must not leave a restored primary waiting to be imported a second time.
    library_guard.check_bound(index, root)
    for dest, src, digest in to_restore:
        with file_ops.staging_file(src) as stage:
            shutil.copyfile(dest, stage)
            if move_engine.sha256_file(stage) != digest:
                report.failures.append(f"{src}: verify mismatch")
                return
            file_ops.publish_new(stage, src)

    # Until cleanup commits, undo can resume from verified disk state even if it
    # was interrupted between two deletions or while restoring the inbox.
    with ExitStack() as stack:
        guards = [stack.enter_context(file_ops.prepare_removal(*pair)) for pair in removals]
        for remove, pair in zip(guards, removals):
            remove(*pair)
    with index:
        index.executemany("DELETE FROM moves WHERE id=?", ((r[0],) for r in rows))
        index.executemany(
            "DELETE FROM files WHERE id=?", ((r[1],) for r in rows if r[1] is not None)
        )
    report.restored += restored
