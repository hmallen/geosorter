"""No-overwrite publication and guarded removal of media files."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import pathing


class MediaConflict(OSError):
    """A path no longer holds the file the operation expects."""


def lookup(path: str | Path) -> os.stat_result | None:
    """Do not treat permission, network, or other I/O errors as absence."""
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def stamp(path: str | Path) -> tuple[int, ...]:
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise MediaConflict(f"Expected a regular file at {path}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


_renameat2 = None
if sys.platform == "linux":
    import ctypes

    _renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if _renameat2:
        _renameat2.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        _renameat2.restype = ctypes.c_int


def publish_new(source: str | Path, destination: str | Path) -> None:
    """Publish on the same volume, refusing even a last-instant collision."""
    if os.name == "nt":
        os.rename(source, destination)  # Windows rename never replaces a file.
        return
    if _renameat2:
        # Atomic on Linux, including filesystems that support rename but not links.
        at_fdcwd, no_replace = -100, 1
        if (
            _renameat2(
                at_fdcwd, os.fsencode(source), at_fdcwd, os.fsencode(destination), no_replace
            )
            == 0
        ):
            return
        code = ctypes.get_errno()
        if code not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise OSError(code, os.strerror(code), str(destination))
    # Plain POSIX rename overwrites. An exclusive hard link fails safely when
    # the filesystem doesn't implement either no-replace mechanism.
    os.link(source, destination, follow_symlinks=False)
    os.unlink(source)


@contextmanager
def staging_file(destination: str | Path):
    """Own only our temporary sibling, never truncate a pre-existing partial."""
    parent = Path(destination).parent
    parent.mkdir(parents=True, exist_ok=True)
    fd, partial = tempfile.mkstemp(dir=parent, prefix=".geosorter-", suffix=".partial")
    os.close(fd)
    try:
        yield partial
    finally:
        Path(partial).unlink(missing_ok=True)


if os.name == "nt":
    import ctypes
    import msvcrt
    import _winapi
    from ctypes import wintypes

    _set_file_information = ctypes.WinDLL(
        "kernel32", use_last_error=True
    ).SetFileInformationByHandle
    _set_file_information.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _set_file_information.restype = wintypes.BOOL

    def _reader(path, *, deleting, renaming=False):
        # Exclude writers for the lifetime of the handle. Only same-volume
        # renames need FILE_SHARE_DELETE in addition to FILE_SHARE_READ.
        share_mode = 1 | (4 if renaming else 0)
        delete_access = 0x10000 if deleting else 0
        handle = _winapi.CreateFile(
            pathing.add_long_prefix(os.path.abspath(path)),
            _winapi.GENERIC_READ | delete_access,
            share_mode,
            0,
            _winapi.OPEN_EXISTING,
            0,
            0,
        )
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise
        return os.fdopen(fd, "rb")

    def _remove_open(stream, path):
        # FileDispositionInfo targets the verified handle, even if its parent
        # directory changes. Closing the handle completes deletion.
        delete = wintypes.BOOL(True)
        if not _set_file_information(
            msvcrt.get_osfhandle(stream.fileno()), 4, ctypes.byref(delete), ctypes.sizeof(delete)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
else:
    import fcntl

    def _reader(path, *, deleting, renaming=False):
        stream = open(path, "rb")
        try:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise
        return stream

    def _remove_open(stream, path):
        os.unlink(path)


@dataclass(frozen=True)
class VerifiedFile:
    """Identity of an open source, valid only inside the verifying context."""

    path: Path
    signature: tuple[int, ...]
    digest: str

    def check(self, path, digest):
        if Path(path) != self.path or digest != self.digest or stamp(path) != self.signature:
            raise MediaConflict(f"File changed during transfer: {path}")


@contextmanager
def verified_file(path: str | Path, *, renaming=False, progress=None):
    """Hash one stable file, retaining its read lock until the caller finishes."""
    before = stamp(path)
    with _reader(path, deleting=False, renaming=renaming) as stream:
        if progress is None:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        else:
            hasher = hashlib.sha256()
            for block in iter(lambda: stream.read(1 << 20), b""):
                hasher.update(block)
                progress(stream.tell(), before[2])
            digest = hasher.hexdigest()
        verified = VerifiedFile(Path(path), before, digest)
        verified.check(path, digest)
        yield verified


def stable_hash(path: str | Path) -> str:
    """Read only a stable regular file. On Windows exclude active uploaders."""
    with verified_file(path) as verified:
        return verified.digest


@contextmanager
def prepare_removal(source: str | Path, keep: str | Path, digest: str):
    """Check a pair and keep both handles open until the whole group is ready.

    The caller can prepare every member before retiring the first. Windows
    share modes exclude writers and path replacement. On POSIX the locks are
    advisory, so also check file identity and change times at the final step.
    """
    before = stamp(source), stamp(keep)
    if os.path.samefile(source, keep):
        raise MediaConflict(f"Source and destination are the same file: {source}")

    def check_identity():
        if before != (stamp(source), stamp(keep)):
            raise MediaConflict(f"File replaced during verification: {source} or {keep}")

    with _reader(keep, deleting=False) as retained, _reader(source, deleting=True) as retiring:
        for stream, path in ((retained, keep), (retiring, source)):
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise MediaConflict(f"File changed, keeping both copies: {path}")
        check_identity()

        def remove(expected_source, expected_keep, expected_digest):
            if (Path(source), Path(keep), digest) != (
                Path(expected_source),
                Path(expected_keep),
                expected_digest,
            ):
                raise MediaConflict(f"Move record changed during verification: {source}")
            check_identity()
            _remove_open(retiring, source)

        yield remove


def remove_verified(source: str | Path, keep: str | Path, digest: str) -> None:
    """Revalidate both copies at the destructive boundary, including on undo."""
    with prepare_removal(source, keep, digest) as remove:
        remove(source, keep, digest)


@contextmanager
def prepare_discard(path: Path, before: tuple[int, ...], digest: str):
    """Guard an explicitly requested broken-file deletion against substitutions."""
    with _reader(path, deleting=True) as stream:
        if stamp(path) != before or hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise MediaConflict(f"File changed since import. Kept {path}")

        def discard():
            if stamp(path) != before:
                raise MediaConflict(f"File changed during verification. Kept {path}")
            _remove_open(stream, path)

        yield discard
