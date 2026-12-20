r"""The ``organize`` pipeline: scan an inbox and file each capture into the library.

This is the integration layer that wires B2 (metadata extraction) and B3
(geocode / tz / path / companion grouping) into the crash-safe
:mod:`geosorter.move_engine`, plus a quarantine router for no-GPS files, a codec
tally, and a duplicate/collision policy. :func:`run_organize` is pure orchestration
returning a :class:`BatchReport`; the click layer (``cli.py``) renders it.

**Group-atomic moves.** A capture (primary + its `.DNG`/`.LRF`/`.SRT`/`_N`
companions) is moved as a unit: every file is copied-and-verified first, and only
if all succeed are the sources deleted — companions first, the primary last. So a
``source_deleted`` row for the primary is a reliable "this whole group is done"
sentinel, and a crash anywhere mid-group recovers on re-run without double-copy or
double-delete (each file is independently idempotent via the move engine).

**Duplicates & collisions** (decision: dedup-then-suffix). A source whose content
hash already exists in ``files`` (from a *different* source — a re-import) is
skipped: relocated into ``<inbox>/_duplicates/`` when ``relocate_duplicates`` is
on, else left in the inbox and recorded in the ``duplicates`` table for the map
UI's review panel (see :mod:`geosorter.duplicates`). A *different-content* file
that resolves to an already-occupied ``dest_path`` is disambiguated with a
``_2``/``_3`` suffix.
"""

from __future__ import annotations

import os
import secrets
import shutil
import sys
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from . import (
    db, duplicates, file_ops, geocoder, grouping, inference,
    library_guard, misc_parser, move_engine, pathing, repair_log, tz_resolver,
)
from .metadata import MediaMetadata, MetadataExtractor

# Files whose extension implies a video when ExifTool cannot read the metadata.
_VIDEO_EXTS = {".mp4", ".mov"}

# Bytes moved between two mid-run free-space rechecks. A recheck is one
# ``shutil.disk_usage`` call (a network round trip over SMB), so it is throttled to
# roughly once per gigabyte rather than once per group at scale.
_FREESPACE_RECHECK_BYTES = 1 << 30  # 1 GiB


@dataclass
class BatchReport:
    """Outcome of one ``organize`` run (or dry-run preview)."""

    batch_id: str
    organized: int = 0
    inferred: int = 0  # subset of `organized` whose location was borrowed (B8)
    quarantined: int = 0
    duplicates_skipped: int = 0
    duplicates_relocated: int = 0  # duplicates moved to <inbox>/_duplicates/ (relocate_duplicates)
    companions: int = 0
    retained_frame_bytes: int = 0  # disk cost of retained hyperlapse frames (B10)
    unclaimed: int = 0  # recognized PANORAMA/MISC paths B10 does not file (B10)
    ratings_applied: int = 0  # files given a star_rating from a MISC catalog (B11)
    warnings: list[str] = field(default_factory=list)  # orphan frame dirs etc. (B10)
    failures: list[str] = field(default_factory=list)
    per_place: dict[str, int] = field(default_factory=dict)
    codec: dict[str, int] = field(default_factory=lambda: {"h264": 0, "h265": 0, "unknown": 0})
    tz_ambiguous: int = 0
    aborted: bool = False
    cancelled: bool = False  # True when a caller-supplied cancel hook halted the run
    dry_run: bool = False
    confirmed: bool = True  # False when the first-run gate was declined


@dataclass
class VerifyReport:
    """Outcome of ``verify-library``."""

    checked: int = 0
    ok: int = 0
    mismatched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    incomplete: list[str] = field(default_factory=list)


def make_batch_id(now: datetime, rand_hex: str) -> str:
    """``YYYYMMDDTHHMMSS-<rand_hex>`` — links files/moves/codec_stats for one run."""
    return now.strftime("%Y%m%dT%H%M%S") + "-" + rand_hex


def is_first_run(conn) -> bool:
    """True when no ``moves`` rows exist yet (a fresh inbox/library)."""
    return conn.execute("SELECT NOT EXISTS(SELECT 1 FROM moves)").fetchone()[0] == 1


# Shared long-path prefix handling lives in pathing (single implementation,
# UNC-aware); the module-local name is kept for the many call sites below.
_strip = pathing.strip_long_prefix


def _quarantine_date(md, primary: Path) -> str:
    """Date folder for a quarantined file: capture-ts date if parseable, else mtime."""
    if md.capture_ts_raw:
        parsed = tz_resolver._parse_naive(md.capture_ts_raw)
        if parsed is not None:
            return parsed.strftime("%Y-%m-%d")
    return datetime.fromtimestamp(primary.stat().st_mtime).strftime("%Y-%m-%d")


def _companion_dest(primary_dest: str, primary_src: Path, companion_src: Path) -> str:
    r"""Destination for a companion: the primary's folder, named off the primary.

    The companion adopts the primary's (possibly suffix-resolved) final stem plus
    any extra suffix from its own original name — so a split-video ``_001`` segment
    keeps its distinguishing tail, and a collision-suffixed primary carries its
    companions to unique names too (in both the organize and quarantine branches).
    The primary's ``\\?\`` long-path prefix, if any, is preserved.
    """
    prefixed = primary_dest.startswith("\\\\?\\")
    final = _strip(primary_dest)
    folder = os.path.dirname(final)
    primary_stem = Path(final).stem
    if companion_src.stem.upper().startswith(primary_src.stem.upper()):
        extra = companion_src.stem[len(primary_src.stem):]
    else:
        extra = "_" + companion_src.stem
    dest = os.path.join(folder, primary_stem + extra + companion_src.suffix)
    # Re-prefix via the UNC-aware helper (a bare "\\?\" + "\\server\..." is invalid).
    return pathing.add_long_prefix(dest) if prefixed else dest


def _frame_dest(primary_dest: str, primary_src: Path, frame_src: Path) -> str:
    r"""Destination for a frame companion: a ``<primary_stem>_frames/`` subfolder.

    Shared by hyperlapse frames (``HYPERLAPSE_0001.JPG``) and panorama tiles
    (``PANO_0002.JPG``). The frame keeps its original DJI name — already unique and
    ordered within the source dir — inside a subfolder beside the primary named off
    the primary's (possibly suffix-resolved) final stem. The primary's ``\\?\``
    long-path prefix, if any, is preserved. ``move_engine`` creates the subfolder.
    """
    prefixed = primary_dest.startswith("\\\\?\\")
    final = _strip(primary_dest)
    folder = os.path.dirname(final)
    primary_stem = Path(final).stem
    dest = os.path.join(folder, primary_stem + "_frames", frame_src.name)
    return pathing.add_long_prefix(dest) if prefixed else dest


def _borrow_frame_gps(group, md, extractor):
    """Return ``md`` with GPS borrowed from the first GPS-bearing frame (B10).

    Frames are pre-sorted by name, so this picks the earliest frame that carries a
    coordinate. If no frame has GPS, ``md`` is returned unchanged (the render then
    falls back to neighbor-GPS inference / quarantine like any other no-GPS file).
    """
    for fpath, ctype in group.companions:
        if ctype != "hyperlapse_frame":
            continue
        fmd = extractor.extract(fpath)
        if fmd.lat is not None and fmd.lon is not None:
            return replace(md, lat=fmd.lat, lon=fmd.lon, gps_source="hyperlapse_frame")
    return md


def _is_duplicate(conn, primary: Path, src_sha: str) -> bool:
    """True if identical content was already organized from a *different* source.

    Gated first on a ``files.sha256`` match. The "mine" check is then: does THIS
    ``(source_path, src_sha)`` pair have a ``moves`` row of any status? Such a row — be
    it ``pending``/``failed`` (an in-flight or failed attempt on the same-volume rename
    path, where the ``files`` + ``moves`` rows are written before the source is renamed,
    keyed on the current hash) or ``copy_verified``/``source_deleted`` — is our own move
    of this exact source+content, not a foreign re-import. So a resumed/retried run never
    skips its own source as a duplicate. The match is keyed on the **current** hash, so a
    genuine duplicate (a different ``source_path``, hence no row) AND a path carrying only
    a STALE row from an older, different-bytes attempt are both still correctly skipped.
    """
    if conn.execute("SELECT 1 FROM files WHERE sha256=? LIMIT 1", (src_sha,)).fetchone() is None:
        return False
    mine = conn.execute(
        "SELECT 1 FROM moves WHERE source_path=? AND source_sha256=? LIMIT 1",
        (str(primary), src_sha),
    ).fetchone()
    return mine is None


def _group_targets(primary, dest, companions):
    targets = [(primary, dest)]
    for source, kind in companions:
        make_path = _frame_dest if kind in ("hyperlapse_frame", "panorama_frame") else _companion_dest
        targets.append((source, make_path(dest, primary, source)))
    return targets


def _retire_superseded_copies(index, primary, digests, companions, report):
    """Release unfinished claims for an upload that changed before cataloging.

    Either the primary or a sidecar can finish uploading while another file
    is being copied. Preserve the old bytes and audit records, and give the
    complete group a fresh set of paths. Never retire a cataloged capture.
    """
    earlier = index.execute(
        "SELECT dest_path, source_sha256 FROM moves WHERE source_path=? "
        "AND file_id IS NULL AND status IN ('pending','copy_verified','failed')",
        (str(primary),),
    ).fetchall()
    for old_dest, old_digest in earlier:
        targets = _group_targets(primary, old_dest, companions)
        if old_digest == digests[primary] and not any(
            index.execute(
                "SELECT 1 FROM moves WHERE source_path=? AND dest_path=? AND source_sha256<>? "
                "AND status IN ('pending','copy_verified','failed')",
                (str(source), dest, digests[source]),
            ).fetchone()
            for source, dest in targets[1:] if source in digests
        ):
            continue
        report.warnings.append(
            f"{primary.name} or a companion changed since an interrupted import. "
            f"Earlier copies at {_strip(old_dest)} will be left in place."
        )
        if report.dry_run:
            continue
        with index:
            for source, dest in targets:
                index.execute(
                    "UPDATE moves SET status='aborted' WHERE source_path=? AND dest_path=? "
                    "AND file_id IS NULL AND status IN ('pending','copy_verified','failed') "
                    "AND NOT EXISTS (SELECT 1 FROM files WHERE dest_path=?) "
                    "AND NOT EXISTS (SELECT 1 FROM file_companions WHERE dest_path=?)",
                    (str(source), dest, dest, dest),
                )


def _plan_destinations(index, primary, digest, proposed, companions):
    """Reserve a common suffix for the whole group, including unindexed files.

    An interrupted copy keeps its original target. Its bytes must still pass
    the move engine's checks. The final publish is always exclusive, because
    checking paths here cannot reserve them on a shared drive.
    """
    previous = index.execute(
        "SELECT dest_path FROM moves WHERE source_path=? AND source_sha256=? "
        "AND status IN ('pending','copy_verified','failed')",
        (str(primary), digest),
    ).fetchone()
    stem, ext = os.path.splitext(proposed)
    number = 1
    while True:
        candidate = previous[0] if previous else proposed if number == 1 else f"{stem}_{number}{ext}"
        targets = _group_targets(primary, candidate, companions)
        keys = {os.path.normcase(_strip(path)) for _, path in targets}
        if len(keys) != len(targets):
            raise file_ops.MediaConflict(f"{primary}: duplicate destinations within one capture")

        for source, path in targets:
            cataloged = index.execute(
                "SELECT 1 FROM files WHERE dest_path=? UNION ALL "
                "SELECT 1 FROM file_companions WHERE dest_path=? LIMIT 1", (path, path)
            ).fetchone()
            claim = index.execute(
                "SELECT source_path, status FROM moves WHERE dest_path=? LIMIT 1", (path,)
            ).fetchone()
            if previous and not cataloged and claim and claim[0] == str(source) and claim[1] in ("copy_verified", "failed", "pending"):
                continue
            if cataloged or claim or file_ops.lookup(_strip(path)) is not None:
                if previous:
                    raise file_ops.MediaConflict(f"Interrupted move's destination is occupied: {path}")
                break
        else:
            return targets
        number += 1


def _relocate_duplicate(index, group, companions, inbox, matched_dest: str, report) -> None:
    """Move a duplicate capture out of the inbox into ``<inbox>/_duplicates/`` + log it.

    Delegates the move/suffix/log mechanics to :func:`duplicates.relocate_group` (the
    single implementation, shared with the review panel's dismiss). On success the
    source's pending-duplicates row (a leftover from a ``relocate_duplicates=off``
    era) is pruned — the physical move IS the record.
    """
    try:
        duplicates.relocate_group(
            Path(inbox), group.primary, [c for c, _t in companions],
            matched_dest, report.batch_id,
        )
    except OSError as exc:
        # A duplicate is already safe in the library, so a relocation failure is
        # non-fatal: record it and leave the rest in place rather than aborting
        # the whole run. The next run rebuilds the group from the primary.
        report.failures.append(str(exc))
        return
    duplicates.prune(index, str(group.primary))
    report.duplicates_relocated += 1


def _linux_mount_id(path: Path) -> str | None:
    """Identify the mount containing a directory, including nested bind mounts."""
    fd = os.open(path, os.O_PATH | os.O_DIRECTORY)
    try:
        with open(f"/proc/self/fdinfo/{fd}", encoding="ascii") as info:
            for line in info:
                if line.startswith("mnt_id:"):
                    return line.partition(":")[2].strip()
    finally:
        os.close(fd)
    return None


def _same_volume(a: Path, b: Path) -> bool:
    """True when the inbox and library can use a same-volume rename.

    Linux rejects renames across separate bind mounts even when st_dev matches.
    If the device or mount is unknown, use the verified copy path, including
    its free-space check, before recording any moves.
    """
    try:
        dev_a = a.stat().st_dev
        if not dev_a or dev_a != b.stat().st_dev:
            return False
        if sys.platform == "linux":
            mount = _linux_mount_id(a)
            return bool(mount) and mount == _linux_mount_id(b)
        return True
    except OSError:
        return False


def _disk_preflight(total_bytes: int, library: Path, margin_bytes: int) -> None:
    """Raise ``OSError`` if the library volume lacks room for the source bytes.

    ``total_bytes`` is the size of the files actually being moved this run (the
    selection-filtered capture groups, primary + companions), and ``margin_bytes``
    is the configurable headroom kept free on top of them.
    """
    library.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(library).free
    if free < total_bytes + margin_bytes:
        mib = 1024 * 1024
        raise OSError(
            f"insufficient disk space at {library}: {free // mib} MiB free, "
            f"need {total_bytes // mib} MiB + {margin_bytes // mib} MiB margin"
        )


def _sweep_stale_partials(index) -> None:
    """Reclaim only the unique temporary siblings recorded by this catalog."""
    for dest, partial in index.execute(
        "SELECT dest_path, partial_path FROM moves WHERE status='pending' AND partial_path IS NOT NULL"
    ):
        move_engine.discard_staging(dest, partial)


def _finalize_renamed_pending(index) -> None:
    """Reconcile a crash after publication/deletion but before the status commit."""
    rows = index.execute(
        "SELECT id, source_path, dest_path, source_sha256 FROM moves "
        "WHERE status IN ('pending', 'copy_verified')"
    ).fetchall()
    with index:
        for move_id, source, dest, digest in rows:
            if file_ops.lookup(source) is not None or file_ops.lookup(_strip(dest)) is None:
                continue
            if file_ops.stable_hash(_strip(dest)) != digest:
                raise file_ops.MediaConflict(f"Interrupted move's destination changed: {dest}")
            index.execute(
                "UPDATE moves SET status='source_deleted', dest_sha256=?, partial_path=NULL, "
                "completed_at=datetime('now') WHERE id=?", (digest, move_id)
            )


def _unextractable_md(path: Path) -> MediaMetadata:
    """Synthetic, no-metadata :class:`MediaMetadata` for an unreadable file.

    Used when ExifTool cannot read a file after every retry: ``media_type`` is
    guessed from the extension and everything else is ``None``/``'none'``, so the
    file routes through the existing no-GPS/no-date quarantine path (filed under
    ``_no-gps/<mtime-date>/``) rather than blocking the pass or being lost.
    """
    media_type = "video" if path.suffix.lower() in _VIDEO_EXTS else "photo"
    return MediaMetadata(
        media_type=media_type, lat=None, lon=None, gps_source="none",
        capture_ts_raw=None, capture_ts_source_tag=None, width=None, height=None,
        duration_s=None, codec=None, codec_raw=None, exif_gps=None, srt_gps=None,
    )


def _close_extractor(extractor) -> None:
    """Terminate an extractor, swallowing errors (it may be a crashed daemon)."""
    try:
        extractor.__exit__(None, None, None)
    except Exception:  # never let cleanup of a dead daemon mask the real outcome
        pass


def _extract_one(group, extractor, extractor_factory, max_failures, report):
    """Extract one group's metadata, restarting a crashed daemon and retrying.

    Returns ``(md, extractor)`` — ``extractor`` may be a fresh instance after a
    restart, so the caller must keep using the returned one. On a per-file error the
    daemon is terminated and a fresh one started (a daemon crash is the failure mode
    this guards against); after ``max_failures`` attempts the file is given a
    synthetic no-metadata md (it will quarantine) and recorded in ``report.failures``.
    """
    attempt = 0
    while True:
        try:
            md = extractor.extract(group.primary)
            # A hyperlapse render carries no GPS of its own; borrow it from the first
            # GPS-bearing frame so the render lands on the map (B10).
            if group.capture_kind == "hyperlapse" and md.lat is None and md.lon is None:
                md = _borrow_frame_gps(group, md, extractor)
            return md, extractor
        except Exception as exc:  # daemon crash, broken pipe, or unreadable file
            attempt += 1
            if attempt >= max_failures:
                report.failures.append(
                    f"{group.primary}: extraction failed after {attempt} attempt(s) "
                    f"({exc}) — quarantined"
                )
                return _unextractable_md(group.primary), extractor
            _close_extractor(extractor)  # restart the (possibly dead) daemon
            # A failure to RE-START the daemon (binary gone, version gate, OS out of
            # handles) is deliberately allowed to propagate and abort the pass rather
            # than being caught: a permanently-broken ExifTool would otherwise silently
            # quarantine every remaining file into _no-gps. Aborting is safer — the
            # sources stay in the inbox and the (idempotent) run resumes once fixed.
            extractor = extractor_factory()
            extractor.__enter__()


def _extract_pass(pending, extractor_factory, chunk_size, max_failures, report):
    """Pass-1 metadata extraction, chunked across fresh ExifTool daemons.

    ``pending`` is ``[(idx, group), ...]`` (the original group index preserved so
    pass-2 inference still keys on it). Each chunk of ``chunk_size`` groups runs under
    its own daemon — bounding daemon memory growth over a 20k-file run and giving a
    natural restart cadence — and any daemon crash inside a chunk restarts and retries
    the offending file (see :func:`_extract_one`), so a crash loses ≤1 file, not the
    whole pass. Returns ``[(idx, group, md), ...]``.
    """
    extracted: list[tuple[int, grouping.CaptureGroup, object]] = []
    for start in range(0, len(pending), chunk_size):
        extractor = extractor_factory()
        extractor.__enter__()
        try:
            for idx, group in pending[start:start + chunk_size]:
                md, extractor = _extract_one(
                    group, extractor, extractor_factory, max_failures, report
                )
                extracted.append((idx, group, md))
        finally:
            _close_extractor(extractor)
    return extracted


def _preview(groups, inbox: Path, library: Path) -> str:
    n = sum(1 + len(g.companions) for g in groups)
    return (
        f"First run on a new library.\n"
        f"  inbox:   {inbox}\n"
        f"  library: {library}\n"
        f"  {len(groups)} captures ({n} files) will be COPIED then their sources DELETED."
    )


def run_organize(
    cfg,
    *,
    dry_run: bool = False,
    assume_yes: bool = False,
    confirm=None,
    progress=None,
    byte_progress=None,
    cancel=None,
    selected_primaries: set[str] | None = None,
    extractor_factory=MetadataExtractor,
    on_plan=None,
    invalidate=None,
) -> BatchReport:
    """Scan ``cfg.inbox_path`` and organize every capture into ``cfg.library_root``.

    ``dry_run`` performs zero filesystem and zero DB writes but returns the same
    counts. ``confirm`` is called once (with a preview string) on the first
    destructive run unless ``assume_yes``; returning False aborts with no writes.
    ``cancel``, if given, is a no-arg predicate polled **between** capture groups
    (never mid-group, so group-atomicity holds); when it returns True the run stops
    and ``report.cancelled`` is set, leaving unprocessed captures in the inbox.
    ``byte_progress``, if given, is called as ``byte_progress(filename, phase, done,
    total)`` during each file's copy/hash so a caller can show live within-file
    progress on a slow drive (the CLI omits it; the HTTP job manager uses it).
    ``selected_primaries``, if given, restricts the run to the capture groups whose
    primary's inbox-relative POSIX path is in the set (a partial import from the map
    UI); ``None`` imports every group (the CLI/headless default). A partial import
    also skips the destructive MISC-catalog archive (ratings are still applied to the
    selected files) so a catalog is never archived while unselected media remains.
    ``extractor_factory`` is injectable for tests. ``on_plan``, if given, is called
    once as ``on_plan(total_groups, total_bytes)`` after the selection filter so a
    caller (the HTTP job manager) can show "N of M captures" and a bytes-based ETA.
    ``invalidate`` (m-fix-stale-derived-cache-thumbnails), if given, is called as
    ``invalidate(dest_path)`` for each library file written this run, so the caller can
    drop any stale derived asset (poster/thumbnail/proxy) at a dest path that previously
    held DIFFERENT content (recover / recycled-name re-file / re-import after undo). It is
    an injected callback (the CLI omits it; the HTTP job manager wires it to
    ``derived.invalidate``) so this Pillow-free move path never imports Pillow/ffmpeg.
    """
    if cfg.inbox_path is None or cfg.library_root is None:
        raise ValueError("organize requires both inbox_path and library_root in geosorter.toml")
    inbox = Path(cfg.inbox_path)
    library = Path(cfg.library_root)
    if not inbox.exists():
        raise ValueError(f"inbox_path does not exist: {inbox}")

    index = db.connect(cfg.index_db_path)
    db.init_index_schema(index)
    geonames = db.connect(cfg.geonames_db_path, integrity_check=False)
    report = BatchReport(batch_id="(dry-run)", dry_run=dry_run)
    try:
        paths = grouping.scan_inbox_files(inbox)
        pre = grouping.prescan_inbox(paths, inbox_root=inbox)
        groups = pre.groups
        if selected_primaries is not None:
            groups = [
                g
                for g in groups
                if g.primary.relative_to(inbox).as_posix() in selected_primaries
            ]
        report.warnings.extend(pre.warnings)
        report.unclaimed = len(pre.unclaimed)

        # Bytes actually being moved this run = the (selection-filtered) groups'
        # primaries + companions. This sizes the disk preflight (no longer the
        # whole-inbox over-count) and feeds the byte-based progress/ETA.
        move_files = [g.primary for g in groups] + [
            cpath for g in groups for cpath, _ctype in g.companions
        ]
        total_bytes = sum(p.stat().st_size for p in move_files if p.exists())
        margin_bytes = int(cfg.disk_margin_gb * (1 << 30))
        if on_plan is not None:  # report the plan totals (M groups, total bytes) once
            on_plan(len(groups), total_bytes)

        if not dry_run and not assume_yes and is_first_run(index):
            if confirm is not None and not confirm(_preview(groups, inbox, library)):
                report.confirmed = False
                return report

        # When the inbox and library share a volume, each capture moves by an atomic
        # server-side rename (no bytes over the wire) — see `_same_volume` /
        # `move_engine.rename_in_place`. A rename adds zero net bytes to the volume, so
        # the disk preflight and the mid-run free-space recheck are both skipped on this
        # path (they cost SMB round trips and can never trip — nothing fills up).
        same_volume = False
        if not dry_run:
            identity = library_guard.identify(index, library, create=True)
            _sweep_stale_partials(index)  # reclaim a crashed prior run's .partial files
            _finalize_renamed_pending(index)  # reconcile rename rows orphaned mid-flip
            same_volume = _same_volume(inbox, library)
            if not same_volume:
                _disk_preflight(total_bytes, library, margin_bytes)
            report.batch_id = make_batch_id(datetime.now(), secrets.token_hex(3))

        # Pass 1 — extract every group's metadata up front (skipping groups a prior
        # run already moved), so a within-run GPS pool exists before any group is
        # geocoded or moved. Chunked across fresh ExifTool daemons with restart-on-
        # failure (a daemon crash at file 15k loses ≤1 file, not the whole pass).
        # Cancel is honoured in pass 2 (the move phase), not here: extraction is
        # read-only and the chunked daemons make it crash-resilient.
        pending = []
        saved = {}
        for idx, group in enumerate(groups):
            prior = _saved_capture(index, group.primary)
            if prior:
                saved[idx] = prior
            elif not move_engine.is_already_moved(index, group.primary):
                pending.append((idx, group))
        extracted = _extract_pass(
            pending, extractor_factory, cfg.extract_chunk_size,
            cfg.extract_max_failures, report,
        )
        if saved and not pending and not dry_run:
            # An interrupted run keeps its original undo batch, even if the
            # only remaining inbox file is the primary.
            batches = {capture.batch_id for capture in saved.values()}
            if len(batches) == 1:
                report.batch_id = batches.pop()

        # Infer locations for no-GPS-but-timestamped captures from time-adjacent
        # GPS-bearing captures in this same batch (conservative: no neighbor in
        # window -> the file quarantines as usual, never relocated far).
        inferred_map = _infer_batch(extracted, cfg.inference_max_gap_minutes)

        # Pass 2 — geocode + group-atomic move each capture (no extractor needed).
        bytes_since_check = 0
        work = [(idx, groups[idx], None) for idx in saved] + extracted
        for idx, group, md in work:
            if report.aborted:
                break
            if cancel is not None and cancel():
                report.cancelled = True
                break
            # Size the group's sources BEFORE the move (they are deleted by it).
            grp_bytes = sum(
                p.stat().st_size
                for p in [group.primary, *(c for c, _t in group.companions)]
                if p.exists()
            )
            # Mid-run free-space recheck, BEFORE committing to this group and throttled
            # to ~once per GB moved (an SMB round trip per check). It requires room for
            # THIS group's bytes AND the margin, so a large clip cannot eat into the
            # configured headroom between rechecks. Checking before (not after) the move
            # means a run that just fits is never falsely aborted on its last group, and
            # an abort leaves this group + the rest in the inbox.
            if not dry_run and not same_volume and bytes_since_check >= _FREESPACE_RECHECK_BYTES:
                bytes_since_check = 0
                if shutil.disk_usage(library).free < grp_bytes + margin_bytes:
                    report.aborted = True
                    report.failures.append(
                        f"aborted mid-run: free space at {library} fell below the "
                        f"{cfg.disk_margin_gb} GB margin"
                    )
                    break
            if not dry_run:
                library_guard.check(library, identity)
            if idx in saved:
                _resume_capture(index, saved[idx], group.primary, cfg, report, same_volume,
                                progress, byte_progress, invalidate)
            else:
                _process_group(group, md, inferred_map.get(idx), index, geonames, cfg, report,
                               progress, byte_progress, same_volume, invalidate)
            bytes_since_check += grp_bytes

        if not dry_run and not report.aborted and not report.cancelled:
            _apply_catalog_ratings(
                index, report, pre.unclaimed, cfg, archive=selected_primaries is None
            )
            index.execute("DELETE FROM codec_stats WHERE batch_id=?", (report.batch_id,))
            index.execute(
                "INSERT INTO codec_stats(batch_id, h264_count, h265_count, unknown_count) "
                "SELECT ?, count(*) FILTER (WHERE codec='h264'), count(*) FILTER (WHERE codec='h265'), "
                "count(*) FILTER (WHERE codec IS NULL OR codec NOT IN ('h264', 'h265')) "
                "FROM files WHERE batch_id=? AND media_type='video'",
                (report.batch_id, report.batch_id),
            )
            index.commit()
        return report
    except OSError as exc:
        if report.batch_id == "(dry-run)" and not dry_run and not isinstance(exc, file_ops.MediaConflict):
            raise
        index.rollback()
        report.aborted = True
        report.failures.append(str(exc))
        return report
    finally:
        geonames.close()
        index.close()


def _infer_batch(extracted, max_gap_minutes: float) -> dict:
    """Within-run neighbor-GPS inference over a pass-1 ``(idx, group, md)`` list.

    Clusters on the RAW naive capture timestamp (``tz_resolver._parse_naive``) —
    the same clock for sources and targets, so same-media-type captures in a
    session compare correctly. A photo (local wall-clock) vs video (UTC)
    cross-match is skewed by the local UTC offset and will usually fall outside the
    window, so the no-GPS file simply quarantines (never a wrong location).
    Returns ``{idx: InferenceResult}`` for the no-GPS captures that found a neighbor.
    """
    items = [
        (
            idx,
            tz_resolver._parse_naive(md.capture_ts_raw) if md.capture_ts_raw else None,
            (md.lat, md.lon) if md.lat is not None and md.lon is not None else None,
        )
        for idx, _group, md in extracted
    ]
    return inference.infer_locations(items, max_gap=timedelta(minutes=max_gap_minutes))


def _apply_catalog_ratings(index, report, unclaimed, cfg, *, archive=True) -> None:
    """Read DJI MISC-catalog star ratings -> ``files.star_rating``, then archive the
    catalog DBs outside ``library_root`` (B11).

    A no-coordinate / stale / corrupt / ambiguous catalog yields no ratings and never
    raises (``misc_parser`` is fail-safe; the apply loop is plain SQL). When
    ``archive`` is true, every ``MISC/*.db`` is preserved by a crash-safe copy to
    ``<index_db_dir>/catalogs/<batch_id>/`` and its inbox source deleted, so the move
    is logged in ``moves`` (``file_id`` NULL) and ``undo`` reverses it. A partial
    import passes ``archive=False`` so the catalog stays in the inbox (ratings are
    still applied to the files filed this run) and is archived by a later full import.
    """
    dbs = [p for p in unclaimed if p.suffix.lower() == ".db"]
    if not dbs:
        return

    # Recover each organized file's lowercased dest filename. The catalog keys are the
    # original DJI basenames, which are a SUFFIX of the renamed dest stem.
    organized = [
        (fid, Path(_strip(dest)).name.lower())
        for fid, dest in index.execute(
            "SELECT id, dest_path FROM files WHERE batch_id=? AND status='organized'",
            (report.batch_id,),
        ).fetchall()
    ]
    catalogs = {p: misc_parser.read_ratings(p) for p in dbs}
    chosen = misc_parser.select_catalog(catalogs, [name for _fid, name in organized])
    if chosen is not None:
        ratings = catalogs[chosen]
        for fid, name in organized:
            # Prefer the longest matching basename so a (theoretical) shorter suffix
            # never shadows the full DJI name.
            match = max((cb for cb in ratings if name.endswith(cb)), key=len, default=None)
            if match is not None:
                index.execute(
                    "UPDATE files SET star_rating=? WHERE id=?", (ratings[match], fid)
                )
                report.ratings_applied += 1
        index.commit()

    archive_dir = Path(cfg.index_db_path).parent / "catalogs" / report.batch_id

    if not archive:
        # Partial import: PRESERVE the catalog's bytes against a card pull, but KEEP
        # the inbox copy (no destructive move, no moves row) so a later import can
        # still apply ratings to the not-yet-filed media. A verified byte-for-byte
        # copy into the same archive dir; idempotent (skip when an identical copy is
        # already there from a crash-resume), and never raises (the media is filed).
        for p in dbs:
            dest = archive_dir / p.name
            try:
                src_sha = move_engine.sha256_file(p)
                if dest.exists() and move_engine.sha256_file(dest) == src_sha:
                    continue
                with file_ops.staging_file(dest) as stage:
                    shutil.copy2(p, stage)
                    if move_engine.sha256_file(stage) != src_sha:
                        raise file_ops.MediaConflict(f"{p}: catalog preserve-copy verify failed")
                    file_ops.publish_new(stage, dest)
            except OSError as exc:
                report.failures.append(f"{p}: catalog preserve-copy error: {exc}")
        return

    for p in dbs:
        dest = str(archive_dir / p.name)
        try:
            if move_engine.is_already_moved(index, p):
                continue
            out = move_engine.copy_and_verify(index, report.batch_id, p, dest)
            if out.status == "failed":
                report.failures.append(f"{p}: catalog archive failed: {out.error}")
                continue
            move_engine.commit_delete(index, p, out.source_sha256)
            # The .db is no longer stranded in the inbox: it left the unclaimed set.
            report.unclaimed -= 1
        except OSError as exc:
            # A catalog vanishing mid-run (removable media) or any IO error must NEVER
            # abort the post-move bookkeeping — the media is already filed. Record it
            # and move on; the .db simply stays where it is.
            report.failures.append(f"{p}: catalog archive error: {exc}")


@dataclass(frozen=True)
class _SavedCapture:
    file_id: int
    batch_id: str
    status: str
    place: str | None
    inferred: bool
    ambiguous: bool
    codec: str | None
    media_type: str


def _saved_capture(index, primary):
    """A partial group may have its only GPS sidecar in the library already."""
    row = index.execute(
        "SELECT f.id, f.batch_id, f.status, f.place_string, f.gps_source='inferred', "
        "f.tz_ambiguous, f.codec, f.media_type, m.source_sha256 "
        "FROM files f JOIN moves m ON m.file_id=f.id AND m.dest_path=f.dest_path "
        "WHERE m.source_path=? AND m.status <> 'source_deleted' ORDER BY m.id DESC LIMIT 1",
        (str(primary),),
    ).fetchone()
    if row is None:
        return None
    if file_ops.stable_hash(primary) != row[-1]:
        raise file_ops.MediaConflict(f"Source changed during an interrupted import: {primary}")
    return _SavedCapture(*row[:-1])


def _resume_capture(index, saved, primary, cfg, report, same_volume, progress, byte_progress, invalidate):
    """Use the durable plan without rebuilding its metadata, paths, or links."""
    if progress is not None:
        progress(f"  {primary.name}")
    rows = index.execute(
        "WITH members AS ("
        "SELECT dest_path, NULL AS kind, 0 AS seq FROM files WHERE id=? UNION ALL "
        "SELECT dest_path, companion_type, id FROM file_companions WHERE primary_file_id=?"
        ") SELECT m.source_path, members.dest_path, m.source_sha256, m.status, members.kind, "
        "m.batch_id FROM members LEFT JOIN moves m ON m.dest_path=members.dest_path "
        "ORDER BY members.seq", (saved.file_id, saved.file_id)
    ).fetchall()
    remaining = []
    digests = {}
    for source, dest, digest, status, kind, batch in rows:
        if not source or batch != saved.batch_id:
            raise file_ops.MediaConflict(f"Missing or inconsistent move record for {dest}")
        if status == "source_deleted":
            if file_ops.stable_hash(_strip(dest)) != digest:
                raise file_ops.MediaConflict(f"Previously moved file changed: {dest}")
            continue
        path = Path(source)
        if file_ops.stable_hash(path) != digest:
            raise file_ops.MediaConflict(f"Interrupted import's source changed: {source}")
        remaining.append((path, dest))
        digests[path] = digest
        if status == "copy_verified":
            same_volume = False  # finish a verified copy even if the mount changed
    if not remaining or remaining[0][0] != primary:
        raise file_ops.MediaConflict(f"Inconsistent primary move record for {primary}")
    if not report.dry_run:
        _transfer_group(index, cfg, saved.batch_id, remaining, digests, same_volume,
                        byte_progress, persist=None)
        _invalidate_moved(invalidate, remaining)
    if saved.status == "quarantined":
        report.quarantined += 1
    else:
        report.organized += 1
        report.inferred += int(bool(saved.inferred))
        place = saved.place or "_unknown"
        report.per_place[place] = report.per_place.get(place, 0) + 1
    report.companions += len(rows) - 1
    report.tz_ambiguous += int(bool(saved.ambiguous))
    if saved.media_type == "video":
        report.codec[saved.codec if saved.codec in ("h264", "h265") else "unknown"] += 1


def _transfer_group(index, cfg, batch_id, targets, digests, same_volume, byte_progress,
                    persist, *, prepared=None):
    """Verify all members, record the capture, then retire the primary last."""
    for source, dest in targets:
        library_guard.check_member(cfg.library_root, dest)
    if same_volume:
        with ExitStack() as stack:
            if prepared is None:  # reopening a saved capture
                prepared = {
                    source: stack.enter_context(file_ops.verified_file(source, renaming=True))
                    for source, _ in targets
                }
            for source, dest in targets:
                prepared[source].check(source, digests[source])
                if file_ops.lookup(_strip(dest)) is not None:
                    raise file_ops.MediaConflict(f"Destination occupied: {dest}")
                move_engine.record_pending(index, batch_id, source, dest, digests[source])
            library_guard.check_bound(index, cfg.library_root)
            if persist:
                persist()
            for source, dest in reversed(targets):
                result = move_engine.rename_in_place(
                    index, batch_id, source, dest, source_sha256=digests[source],
                    prepared=prepared[source],
                )
                if result.status != "source_deleted":
                    raise file_ops.MediaConflict(f"{source}: {result.error or result.status}")
        return

    for source, dest in targets:
        tick = None
        if byte_progress:
            def tick(phase, done, total, name=source.name):
                byte_progress(name, phase, done, total)
        result = move_engine.copy_and_verify(
            index, batch_id, source, dest, source_sha256=digests[source], progress=tick,
            retry_attempts=cfg.copy_retry_attempts, retry_backoff_s=cfg.copy_retry_backoff_s,
        )
        if result.status != "copy_verified":
            raise file_ops.MediaConflict(f"{source}: {result.error or result.status}")

    # A later sidecar can take minutes to copy. Validate the entire set again
    # and keep the files protected through the final, primary-last delete.
    with ExitStack() as stack:
        removals = {
            source: stack.enter_context(file_ops.prepare_removal(source, _strip(dest), digests[source]))
            for source, dest in targets
        }
        library_guard.check_bound(index, cfg.library_root)
        if persist:
            persist()
        for source, _ in reversed(targets):
            move_engine.commit_delete(index, source, digests[source], prepared=removals[source])


def _process_group(group, md, inferred, index, geonames, cfg, report,
                   progress, byte_progress, same_volume, invalidate) -> None:
    primary = group.primary
    dry_run = report.dry_run
    library = Path(cfg.library_root)

    # Effective companion set: a hyperlapse group with retention off files the render
    # alone (its frames stay in the inbox), so they leave the move/persist set here.
    companions = group.companions
    if group.capture_kind == "hyperlapse" and not cfg.retain_hyperlapse_frames:
        companions = [(p, t) for p, t in companions if t != "hyperlapse_frame"]
    frame_count = (
        sum(1 for _, t in companions if t in ("hyperlapse_frame", "panorama_frame"))
        if group.capture_kind in ("hyperlapse", "panorama")
        else None
    )
    # Source sizes for the retained-frame report. Guarded with ``exists()`` because a
    # crash-resume can re-enter here with some frame sources already deleted (the
    # primary's source_deleted sentinel is what gates a full skip, not per-frame).
    frame_bytes = sum(
        p.stat().st_size
        for p, t in companions
        if t == "hyperlapse_frame" and p.exists()
    )

    if md.media_type == "video":  # codec stats are a video-only tally (HEVC decision)
        report.codec[md.codec if md.codec in ("h264", "h265") else "unknown"] += 1
    if progress is not None:
        progress(f"  {primary.name}")

    # Borrow a time-adjacent neighbor's GPS when this capture has none (B8). A
    # hyperlapse render already borrowed its frame GPS in pass 1, so this only
    # applies to the rare frame-less / GPS-less case. The borrowed coordinate then
    # flows through tz/geocode/path exactly like real GPS.
    if md.lat is None and md.lon is None and inferred is not None:
        md = replace(md, lat=inferred.lat, lon=inferred.lon, gps_source="inferred")
    was_inferred = md.gps_source == "inferred"

    local = tz_resolver.resolve_local_time(
        md.lat, md.lon, md.capture_ts_raw, md.capture_ts_source_tag
    )
    quarantine = md.lat is None or md.lon is None or local.local_date is None

    geo = None
    if quarantine:
        qdate = pathing.sanitize_component(_quarantine_date(md, primary), fallback="undated")
        primary_dest = os.path.join(str(library), "_no-gps", qdate, primary.name)
    else:
        geo = geocoder.reverse_geocode(
            geonames, md.lat, md.lon, cache_conn=(None if dry_run else index),
            feature_proximity_km=cfg.feature_proximity_km,
        )
        primary_dest = pathing.compute_dest_path(library, geo, local, primary.stem, primary.suffix)

    with ExitStack() as stack:
        prepared = {}

        def read_source(source):
            tick = None
            if byte_progress:
                def tick(done, total):
                    byte_progress(source.name, "hashing", done, total)
            guard = file_ops.verified_file(source, renaming=same_volume, progress=tick)
            if same_volume:
                # Hold the primary and companions from the first read through
                # the last rename, without re-reading a multi-GB source.
                prepared[source] = stack.enter_context(guard)
                return prepared[source].digest
            with guard as verified:
                return verified.digest

        src_sha = read_source(primary)
        if _is_duplicate(index, primary, src_sha):
            report.duplicates_skipped += 1
            if not dry_run:
                matched = index.execute(
                    "SELECT id, dest_path FROM files WHERE sha256=? LIMIT 1", (src_sha,)
                ).fetchone()
                if cfg.relocate_duplicates:
                    _relocate_duplicate(index, group, companions, cfg.inbox_path,
                                        _strip(matched[1]), report)
                else:
                    duplicates.record(
                        index, source_path=str(primary), sha256=src_sha,
                        companion_paths=[str(c) for c, _t in companions],
                        matched_file_id=matched[0], matched_dest_path=_strip(matched[1]),
                        batch_id=report.batch_id,
                    )
            return

        digests = {primary: src_sha}
        if not dry_run:
            for source, _ in companions:
                digests[source] = read_source(source)

        _retire_superseded_copies(index, primary, digests, companions, report)
        targets = _plan_destinations(index, primary, src_sha, primary_dest, companions)
        if not dry_run:
            def persist():
                _persist(index, report, md, geo, local, quarantine, primary, targets[0][1],
                         companions, targets, digests, group.capture_kind, frame_count)

            _transfer_group(index, cfg, report.batch_id, targets, digests, same_volume,
                            byte_progress, persist, prepared=prepared)
            _invalidate_moved(invalidate, targets)
    _tally(report, companions, geo, quarantine, local, was_inferred, frame_bytes)


def _invalidate_moved(invalidate, files_to_move) -> None:
    """Drop any stale derived asset for each library file written this group.

    (m-fix-stale-derived-cache-thumbnails) ``invalidate`` is an injected
    ``invalidate(dest_path)`` callback (or ``None``) — the caller wires it to
    ``derived.invalidate`` so this Pillow-free move path never imports Pillow. A dest may
    have previously held DIFFERENT content (recover / recycled-name re-file / re-import
    after undo), whose poster/thumbnail/proxy would otherwise be served for the new file.
    """
    if invalidate is None:
        return
    for _sp, dp in files_to_move:
        invalidate(str(dp))


def _persist(index, report, md, geo, local, quarantine, primary, primary_dest,
             companions, files_to_move, digests, capture_kind, frame_count) -> None:
    """Commit the group before any original disappears from its inbox path."""
    cur = index.execute(
        "INSERT INTO files(geonameid, place_string, dest_path, filename, media_type, "
        "capture_ts_utc, capture_ts_local, local_date, lat, lon, gps_source, "
        "geocode_confidence, tz_ambiguous, codec, width, height, duration_s, sha256, "
        "status, batch_id, capture_kind, frame_count) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            geo.geonameid if geo else None,
            geo.place_string if geo else None,
            primary_dest,
            os.path.basename(_strip(primary_dest)),
            md.media_type,
            local.capture_ts_utc,
            local.capture_ts_local,
            local.local_date,
            md.lat,
            md.lon,
            md.gps_source,
            geo.geocode_confidence if geo else None,
            int(local.tz_ambiguous),
            md.codec,
            md.width,
            md.height,
            md.duration_s,
            digests[primary],
            "quarantined" if quarantine else "organized",
            report.batch_id,
            capture_kind,
            frame_count,
        ),
    )
    file_id = cur.lastrowid

    # Link only this transfer. Reused card paths (including an identical SRT)
    # can have several older moves that must remain in their own undo batches.
    for source, dest in files_to_move:
        changed = index.execute(
            "UPDATE moves SET file_id=?, batch_id=? WHERE source_path=? "
            "AND source_sha256=? AND dest_path=? AND file_id IS NULL "
            "AND status IN ('pending','copy_verified','failed')",
            (file_id if source == primary else None, report.batch_id,
             str(source), digests[source], dest),
        )
        if changed.rowcount != 1:
            raise file_ops.MediaConflict(f"Unexpected move record for {source}")
    for (cpath, ctype), (_sp, cdest) in zip(companions, files_to_move[1:]):
        index.execute(
            "INSERT INTO file_companions(primary_file_id, dest_path, companion_type) VALUES (?,?,?)",
            (file_id, cdest, ctype),
        )
    # A source that files successfully is no pending duplicate: drop any stale row
    # (the matched library file was undone, so this run imported the former dup).
    duplicates.prune(index, str(primary))
    index.commit()


def _tally(report, companions, geo, quarantine, local, was_inferred=False,
           frame_bytes=0) -> None:
    if quarantine:
        report.quarantined += 1
    else:
        report.organized += 1
        if was_inferred:
            report.inferred += 1
        place = (geo.place_string if geo and geo.place_string else "_unknown")
        report.per_place[place] = report.per_place.get(place, 0) + 1
    report.companions += len(companions)
    report.retained_frame_bytes += frame_bytes
    if local.tz_ambiguous:
        report.tz_ambiguous += 1


def verify_library(cfg) -> VerifyReport:
    """Recompute on-disk hashes of organized files vs the verified ``moves.dest_sha256``."""
    index = db.connect(cfg.index_db_path)
    db.init_index_schema(index)  # tolerate a never-organized library (empty moves)
    report = VerifyReport()
    try:
        repair_log.reconcile(index, cfg.library_root)
        # A matching hash alone does not establish a usable catalog entry.
        # Report unfinished moves, split batches, and unlinked media separately.
        report.incomplete.extend(
            _strip(row[0]) for row in index.execute("SELECT dest_path FROM repair_pending")
        )
        expected = {}
        for path, digest, status, file_id, batch in index.execute(
            "SELECT dest_path, dest_sha256, status, file_id, batch_id FROM moves "
            "WHERE status IN ('copy_verified','source_deleted')"
        ):
            expected[path] = (digest, file_id, batch)
            if status != "source_deleted" or not digest:
                report.incomplete.append(_strip(path))
        linked = set()
        for path, file_id, digest, batch in index.execute(
            "SELECT dest_path, id, sha256, batch_id FROM files UNION ALL "
            "SELECT c.dest_path, NULL, NULL, f.batch_id FROM file_companions c "
            "JOIN files f ON f.id=c.primary_file_id"
        ):
            logged = expected.get(path)
            if (not logged or logged[1:] != (file_id, batch)
                    or (digest is not None and digest != logged[0]) or path in linked):
                report.incomplete.append(_strip(path))
            linked.add(path)
            expected.setdefault(path, (digest, file_id, batch))

        for path, (digest, _, _) in expected.items():
            on_disk = _strip(path)
            # Archived DJI MISC databases intentionally have no files row.
            if path not in linked and Path(on_disk).suffix.lower() != ".db":
                report.incomplete.append(on_disk)
            report.checked += 1
            if file_ops.lookup(on_disk) is None:
                report.missing.append(on_disk)
            elif digest and file_ops.stable_hash(on_disk) == digest:
                report.ok += 1
            else:
                report.mismatched.append(on_disk)
        report.incomplete = sorted(set(report.incomplete))
        return report
    finally:
        index.close()
