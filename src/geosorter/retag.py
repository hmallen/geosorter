r"""Manual map-click re-tag (Phase 2 / B8): re-file an organized capture to new GPS.

The user clicks the map to correct (or assign) an already-organized capture's
location. ``retag_file`` re-geocodes the clicked coordinate, recomputes the
destination from the file's **stored** ``capture_ts_utc`` against the new
timezone, and moves the capture (primary + companions) to the new place/date
folder with the same crash-safe **copy -> verify -> publish exclusively -> delete** discipline
as :mod:`geosorter.move_engine` / :mod:`geosorter.undo` (staging is on
the destination volume). The ``files`` / ``file_companions`` /
``moves`` rows are updated in place (``dest_sha256`` is unchanged -- the bytes do
not change), and the provenance becomes ``gps_source='manual'``.

The move is **group-atomic** (every file is copied + verified before any old copy
is deleted) and idempotent within a call by disk state: a verified copy always
exists at the new path before the old is removed, so a crash never loses data and
never clobbers unrelated content.
"""

from __future__ import annotations

import os
import shutil
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import config, db, derived, file_ops, geocoder, library_guard, pathing, repair_log, tz_resolver
from .organize import _companion_dest, _strip


@dataclass
class RetagReport:
    """Outcome of one :func:`retag_file` call."""

    file_id: int | None = None
    status: str = ""  # 'retagged' | 'not_found' | 'failed'
    old_dest: str | None = None
    new_dest: str | None = None
    place_string: str | None = None
    moved: int = 0  # files physically relocated (0 when the path is unchanged)
    error: str | None = None


class _RetagError(Exception):
    """Internal: a re-tag move could not be completed safely."""


def _dji_orig(filename: str) -> str:
    """Recover the original DJI stem from a stored ``<date>_<time>_<orig><ext>`` name.

    The date (``YYYY-MM-DD``) and time (``HH-MM-SS``) tokens contain no ``_``, so
    splitting the stem on ``_`` with ``maxsplit=2`` isolates the original stem.
    """
    stem = os.path.splitext(filename)[0]
    parts = stem.split("_", 2)
    return parts[2] if len(parts) == 3 else stem


def _resolve_collision(index, file_id: int, dest_path: str) -> str:
    """Suffix ``dest_path`` with ``_2``/``_3``/... if a *different* file already holds it.

    ``files.dest_path`` is ``UNIQUE``; re-filing onto a path another organized capture
    occupies would violate the constraint (and, worse, only after the bytes were
    copied). Mirrors the import suffix policy, keyed on the file
    id (our own row, still at the old path, never matches the new path). Disk presence
    is intentionally *not* consulted here — a new path already holding our own verified
    bytes is a legitimate resume that :func:`_relocate` accepts.
    """
    stem, ext = os.path.splitext(dest_path)
    candidate = dest_path
    n = 2
    while True:
        row = index.execute(
            "SELECT id FROM files WHERE dest_path=? LIMIT 1", (candidate,)
        ).fetchone()
        if row is None or row[0] == file_id:
            return candidate
        candidate = f"{stem}_{n}{ext}"
        n += 1


def _stored_sha(index, dest_path: str) -> str | None:
    row = index.execute(
        "SELECT dest_sha256 FROM moves WHERE dest_path=? AND dest_sha256 IS NOT NULL LIMIT 1",
        (dest_path,),
    ).fetchone()
    return row[0] if row else None


def retag_file(cfg, file_id: int, lat: float, lon: float, *, progress=None) -> RetagReport:
    """Re-file the organized capture ``file_id`` to the place implied by ``(lat, lon)``.

    Returns a :class:`RetagReport`. ``status`` is ``'not_found'`` when the id is
    unknown or not ``organized``, ``'failed'`` on a verify/IO error or an
    unresolvable timezone (no rows changed), else ``'retagged'``. ``progress`` is a
    per-file one-arg callback (mirrors :func:`geosorter.organize.run_organize`).

    "No move needed" is decided by the recomputed destination equalling the current
    one, not by coordinate equality: re-geocoding the same coordinate can yield a
    different destination if the geonames data or thresholds changed since organize —
    that is intended (the click re-runs the current geocoder), just noted here.
    """
    library = Path(cfg.library_root)
    index = db.connect(cfg.index_db_path)
    db.init_index_schema(index)
    geonames = db.connect(cfg.geonames_db_path, integrity_check=False)
    try:
        library_guard.check_bound(index, library)
        repair_log.reconcile(index, library)
        row = index.execute(
            "SELECT dest_path, filename, capture_ts_utc FROM files "
            "WHERE id=? AND status='organized'",
            (file_id,),
        ).fetchone()
        if row is None:
            return RetagReport(file_id=file_id, status="not_found")
        old_primary_dest, filename, capture_ts_utc = row
        report = RetagReport(file_id=file_id, old_dest=old_primary_dest)

        geo = geocoder.reverse_geocode(
            geonames, lat, lon, cache_conn=index,
            feature_proximity_km=cfg.feature_proximity_km,
        )
        local = tz_resolver.local_time_from_utc(lat, lon, capture_ts_utc)
        if not local.local_date or not local.local_time_hms:
            report.status = "failed"
            report.error = "could not resolve a local time for the new location"
            return report

        ext = os.path.splitext(filename)[1]
        new_primary_dest = pathing.compute_dest_path(
            library, geo, local, _dji_orig(filename), ext
        )
        # Disambiguate against a different organized capture already at that path
        # (files.dest_path is UNIQUE) before computing companion paths off it.
        new_primary_dest = _resolve_collision(index, file_id, new_primary_dest)
        report.new_dest = new_primary_dest
        report.place_string = geo.place_string

        # Old + new path for the primary and every companion. _companion_dest
        # derives each companion's new name from the new primary name using the
        # same stem-prefix rule organize used on the way in.
        old_primary = Path(_strip(old_primary_dest))
        pairs = [(old_primary_dest, new_primary_dest)]
        companions = index.execute(
            "SELECT dest_path FROM file_companions WHERE primary_file_id=? ORDER BY id",
            (file_id,),
        ).fetchall()
        for (old_comp_dest,) in companions:
            new_comp_dest = _companion_dest(
                new_primary_dest, old_primary, Path(_strip(old_comp_dest))
            )
            pairs.append((old_comp_dest, new_comp_dest))

        try:
            with _relocate(index, pairs, progress) as moved:
                # Update the index in one commit: the primary's files row (geo + provenance
                # + new path), each companion's path, and every moves row's dest_path. The
                # dest_sha256 stays as-is because the content is unchanged.
                index.execute(
                    "UPDATE files SET geonameid=?, place_string=?, lat=?, lon=?, "
                    "gps_source='manual', capture_ts_local=?, local_date=?, dest_path=?, "
                    "filename=? WHERE id=?",
                    (geo.geonameid, geo.place_string, lat, lon,
                     local.capture_ts_local, local.local_date, new_primary_dest,
                     os.path.basename(_strip(new_primary_dest)), file_id),
                )
                for old_dest, new_dest in pairs:
                    if old_dest != new_dest:
                        index.execute(
                            "UPDATE moves SET dest_path=? WHERE dest_path=?", (new_dest, old_dest)
                        )
                for (old_comp_dest,), (_old, new_comp_dest) in zip(companions, pairs[1:]):
                    index.execute(
                        "UPDATE file_companions SET dest_path=? WHERE primary_file_id=? AND dest_path=?",
                        (new_comp_dest, file_id, old_comp_dest),
                    )
        except _RetagError as err:
            report.status = "failed"
            report.error = str(err)
            return report

        # Invalidate the derived cache (poster/thumb/preview/proxy/stitch) for BOTH the
        # vacated OLD paths and the freshly-written NEW paths
        # (m-fix-stale-derived-cache-thumbnails): the new path may have held a different
        # capture's stale assets, and the old path's assets are now orphaned.
        cache_dir = cfg.cache_dir or config.default_cache_dir()
        proxy_cache_dir = config.resolve_proxy_cache_dir(cfg)
        for old_dest, new_dest in pairs:
            if old_dest != new_dest:
                for d in (old_dest, new_dest):
                    derived.invalidate(
                        cache_dir, proxy_cache_dir,
                        pathing.library_rel_key(library, d),
                    )

        report.moved = moved
        report.status = "retagged"
        return report
    finally:
        geonames.close()
        index.close()


@contextmanager
def _relocate(index, pairs, progress):
    """Publish exclusively and keep both copies guarded through the catalog commit."""
    moved = 0
    removals = []
    targets = {os.path.normcase(_strip(new)) for _, new in pairs}
    if len(targets) != len(pairs):
        raise _RetagError("Duplicate relocation destinations for the same capture")
    try:
        for old, new in pairs:
            if old == new:
                continue
            old_path, new_path = _strip(old), _strip(new)
            if progress is not None:
                progress(f"  {os.path.basename(new_path)}")
            if index.execute(
                "SELECT 1 FROM moves WHERE dest_path=? AND status<>'source_deleted' "
                "UNION ALL SELECT 1 FROM repair_pending WHERE dest_path=? LIMIT 1",
                (old, old),
            ).fetchone():
                raise _RetagError("Finish the interrupted import or repair before moving this capture.")
            if index.execute(
                "SELECT 1 FROM moves WHERE dest_path=? UNION ALL "
                "SELECT 1 FROM files WHERE dest_path=? UNION ALL "
                "SELECT 1 FROM file_companions WHERE dest_path=? LIMIT 1", (new, new, new)
            ).fetchone():
                raise _RetagError(f"Destination already assigned to another capture: {new_path}")
            digest = _stored_sha(index, old) or file_ops.stable_hash(old_path)
            if file_ops.lookup(new_path) is not None:
                if file_ops.stable_hash(new_path) != digest:
                    raise _RetagError(f"{new_path}: destination occupied by different content")
            else:
                with file_ops.staging_file(new_path) as stage:
                    shutil.copyfile(old_path, stage)
                    if file_ops.stable_hash(stage) != digest:
                        raise _RetagError(f"{new_path}: verify mismatch after copy")
                    file_ops.publish_new(stage, new_path)
                moved += 1
            if file_ops.lookup(old_path) is not None:
                removals.append((old_path, new_path, digest))

        with ExitStack() as stack:
            guards = [stack.enter_context(file_ops.prepare_removal(*pair)) for pair in removals]
            with index:
                yield moved
            for remove, pair in zip(guards, removals):
                remove(*pair)
    except OSError as exc:
        raise _RetagError(str(exc)) from exc
