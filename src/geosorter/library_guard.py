"""Prevent a missing or remapped library from looking like an empty one."""

from __future__ import annotations

import os
from pathlib import Path

from . import file_ops, pathing


def _key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(pathing.strip_long_prefix(str(path))))


def _identity(root: Path) -> tuple[str, str, str]:
    try:
        info = root.stat()
        # stat alone can be cached even after a network drive becomes unreadable.
        with os.scandir(root) as entries:
            next(entries, None)
    except OSError as exc:
        raise OSError(f"Library is unavailable at {root}. Reconnect it and retry. {exc}") from exc
    return _key(root), str(info.st_dev), str(info.st_ino)


def check(root, expected):
    if _identity(Path(root)) != expected:
        raise OSError(f"Library changed at {root}. Reconnect the original drive and folder.")


def check_member(root, path) -> None:
    """A changed library setting must never authorize pruning the old tree."""
    library, dest = _key(root), _key(path)
    if os.path.commonpath((library, dest)) != library or dest == library:
        raise ValueError(f"Catalog path is outside the configured library: {path}")


def check_bound(index, root):
    """Check a previously recorded root without binding a legacy catalog."""
    saved = index.execute(
        "SELECT root_path, device, directory_id FROM library_identity WHERE singleton=1"
    ).fetchone()
    if saved:
        if root is None:
            raise ValueError("Configure the library folder before continuing.")
        check(root, tuple(saved))
        return tuple(saved)
    return None


def _has_anchor(index, root, *, resuming):
    for dest, digest in index.execute("SELECT dest_path, sha256 FROM files ORDER BY id"):
        check_member(root, dest)
        path = pathing.strip_long_prefix(dest)
        if digest and file_ops.lookup(path) is not None and file_ops.stable_hash(path) == digest:
            return True

    if resuming:
        # A pre-v8 first import can stop after moving its only sidecar. The
        # primary is still in the inbox. Require proof of both members before
        # allowing organize to resume from this otherwise empty library.
        for source, primary_sha, dest, side_sha in index.execute(
            "SELECT p.source_path, p.source_sha256, c.dest_path, s.source_sha256 "
            "FROM files f JOIN moves p ON p.file_id=f.id AND p.dest_path=f.dest_path "
            "JOIN file_companions c ON c.primary_file_id=f.id "
            "JOIN moves s ON s.dest_path=c.dest_path AND s.batch_id=p.batch_id "
            "WHERE p.status IN ('pending','failed','copy_verified') "
            "AND s.status IN ('pending','source_deleted','copy_verified')"
        ):
            check_member(root, dest)
            path = pathing.strip_long_prefix(dest)
            if (
                file_ops.lookup(path) is not None
                and file_ops.lookup(source) is not None
                and file_ops.stable_hash(path) == side_sha
                and file_ops.stable_hash(source) == primary_sha
            ):
                return True
    return False


def check_prune(index, root, expected):
    """Some network shares expose zero for a device or directory identifier."""
    check(root, expected)
    if "0" in expected[1:] and not _has_anchor(index, root, resuming=False):
        raise OSError(
            "Cannot prove the library identity on this drive. Restore an indexed "
            "capture or reconnect the original share before rescanning."
        )


def identify(index, root, *, create=False, remember=True):
    """Bind a new catalog, or prove that an existing one still refers here.

    Older catalogs lack a root id. Match a real indexed capture before
    binding one, so an empty mount point cannot become the new identity.
    """
    if root is None:
        raise ValueError("Configure the library folder before continuing.")
    root = Path(root)
    saved = check_bound(index, root)
    if saved:
        return saved
    populated = index.execute("SELECT 1 FROM files LIMIT 1").fetchone()
    if create and not populated:
        root.mkdir(parents=True, exist_ok=True)
    current = _identity(root)
    if populated and not _has_anchor(index, root, resuming=create):
        raise ValueError(
            f"Cannot confirm the original library at {root}. Reconnect the drive or "
            "restore one indexed capture before continuing. The catalog was preserved."
        )
    check(root, current)
    if remember:
        with index:
            index.execute(
                "INSERT OR IGNORE INTO library_identity(singleton, root_path, device, directory_id) "
                "VALUES (1, ?, ?, ?)",
                current,
            )
            bound = index.execute(
                "SELECT root_path, device, directory_id FROM library_identity WHERE singleton=1"
            ).fetchone()
            if tuple(bound) != current:
                raise ValueError("Another import selected a different library.")
    return current
