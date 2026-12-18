"""Resolve a flight selection to a bounded, immutable cut of catalog originals.

There are two kinds of split. Consecutive primaries appear in the flight
catalog, while DJI's numbered continuations are stored in file_companions.
Only the server resolves either kind to a path. No export writes to the index.
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import ExitStack, closing, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from . import clip_media, config, db, derived, file_ops, library_guard, pathing, video_markers
from .clip_media import Cancelled, ClipError, Media, probe

MAX_PARTS = 16
MAX_SECONDS = 30 * 60
DOWNLOAD_TTL = 30 * 60
CONTINUITY_MS = 2_000  # Same inclusive, rolling interval as flightGroups.ts.
STALE = "The recording changed or moved. Reload the library and select the clip again."


class ClipRange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)

    file_id: int = Field(gt=0, le=2**63 - 1)
    companion_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    version: str = Field(pattern=r"^[a-f0-9]{32}$")
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)


class ClipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    ranges: list[ClipRange] = Field(min_length=1, max_length=MAX_PARTS)
    confirm_join: bool = False
    include_audio: bool = True


@dataclass(frozen=True)
class Recording:
    file_id: int
    companion_id: int | None
    path: Path
    digest: str | None
    start_ms: int | None
    revision: str
    segment: int | None = None


@dataclass(frozen=True)
class Source:
    recording: Recording
    signature: tuple[int, ...]
    media: Media
    version: str


@dataclass(frozen=True)
class Cut:
    source: Source
    start_frame: int
    end_frame: int  # exclusive

    @property
    def frames(self) -> int:
        return self.end_frame - self.start_frame


@dataclass(frozen=True)
class Plan:
    cuts: tuple[Cut, ...]
    audio: bool

    @property
    def frames(self) -> int:
        return sum(cut.frames for cut in self.cuts)

    @property
    def duration_s(self) -> float:
        return float(self.frames / self.cuts[0].source.media.rate)


def _instant(value: str | None) -> int | None:
    if not value or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:[0-5]\d)", value
    ):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return int(stamp.replace(microsecond=0).timestamp()) * 1000 + stamp.microsecond // 1000
    except (ValueError, OverflowError, OSError):
        return None


def _flight(conn: sqlite3.Connection, anchor: int) -> list[sqlite3.Row]:
    """Rebuild membership independently of the browser, including hidden files."""
    rows = conn.execute(
        "SELECT id, dest_path, sha256, capture_ts_local, duration_s, batch_id, "
        "lat, lon, place_string FROM files "
        f"WHERE {video_markers.ELIGIBLE} AND capture_kind IS NULL"
    )
    timed = []
    for row in rows:
        start = _instant(row["capture_ts_local"])
        duration = row["duration_s"]
        if start is None or not duration or not math.isfinite(duration) or duration <= 0:
            if row["id"] == anchor:
                return [row]
            continue
        timed.append((start, row["id"], start + duration * 1000, row))

    members = []
    end = -math.inf
    found = False
    for start, file_id, stop, row in sorted(timed):
        if start > end + CONTINUITY_MS:
            if found:
                break
            members = []
        members.append(row)
        end = max(end, stop)
        found |= file_id == anchor
    if not found:
        raise ClipError("Select an ordinary video in the organized library.", 404)
    return members


def _version(*values) -> str:
    # Opaque revision, including the catalog digest and the actual file's stat.
    # Never send absolute paths or content hashes back to the browser.
    return hashlib.blake2s(repr(values).encode(), digest_size=16).hexdigest()


def _segment(primary: Path, other: Path) -> int | None:
    """Recognize both naming forms emitted by organize._companion_dest.

    A missing base recording makes e.g. DJI_0003_001 the primary. Its
    continuation then keeps its entire original stem after the new prefix.
    """
    if other.parent != primary.parent or other.suffix.lower() not in (".mp4", ".mov"):
        return None
    match = re.fullmatch(re.escape(primary.stem) + r"_(?:DJI_(?:\d{14}_\d+_[a-z]+|\d+)_)?(\d+)",
                         other.stem, re.IGNORECASE)
    return int(match[1]) if match else None


def _recordings(cfg, anchor: int) -> list[Recording]:
    try:
        with closing(db.connect(cfg.index_db_path, integrity_check=False)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            library_guard.check_bound(conn, cfg.library_root)
            result = []
            for row in _flight(conn, anchor):
                file_id = row["id"]
                primary = Path(pathing.strip_long_prefix(row["dest_path"]))
                revision = _version(tuple(row))
                result.append(Recording(file_id, None, primary, row["sha256"],
                                        _instant(row["capture_ts_local"]), revision))
                # 'other' includes unrelated sidecars too. Accept only the
                # numbered video siblings produced by organize._companion_dest.
                parts = []
                for sibling in conn.execute(
                    "SELECT c.id, c.dest_path, CASE WHEN COUNT(DISTINCT m.dest_sha256)=1 "
                    "THEN MIN(m.dest_sha256) END AS dest_sha256 FROM file_companions c "
                    "LEFT JOIN moves m ON m.dest_path=c.dest_path AND m.batch_id IS ? "
                    "AND m.status='source_deleted' AND m.file_id IS NULL "
                    "WHERE c.primary_file_id=? AND c.companion_type='other' GROUP BY c.id",
                    (row["batch_id"], file_id),
                ):
                    path = Path(pathing.strip_long_prefix(sibling["dest_path"]))
                    segment = _segment(primary, path)
                    if segment is not None:
                        parts.append((segment, sibling["id"], path, sibling["dest_sha256"]))
                for segment, cid, path, digest in sorted(parts):
                    result.append(Recording(file_id, cid, path, digest, None, revision, segment))
            return result
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise ClipError("Reconnect the original library and retry the export.", 409) from exc


def _source(cfg, recording: Recording) -> Source:
    path = recording.path
    if not recording.digest:
        raise ClipError("The split file has no verified import record. Verify the library first.")
    try:
        library_guard.check_member(cfg.library_root, path)
        resolved = path.resolve(strict=True)
        root = Path(cfg.library_root).resolve(strict=True)
        if (not resolved.is_relative_to(root) or path.suffix.lower() not in (".mov", ".mp4")
                or derived.CACHE_DIRNAME.lower() in (p.lower() for p in resolved.parts)):
            raise ClipError("This source is not an organized original.", 403)
        signature = file_ops.stamp(path)
        media = probe(path, signature)
        if file_ops.stamp(path) != signature:
            raise ClipError(STALE, 409)
    except (OSError, ValueError) as exc:
        raise ClipError("This recording is unavailable. Reconnect the library and retry.", 409) from exc
    return Source(recording, signature, media, _version(recording, signature))


def sources(cfg, anchor: int, companion_id: int | None = None) -> dict:
    """Report formats and join timing before starting a job.

    Limit probing to the reachable window around the open video. One bad
    recording should not prevent cutting a different part of the flight.
    """
    recordings = _recordings(cfg, anchor)
    center = next((i for i, r in enumerate(recordings)
                   if r.file_id == anchor and r.companion_id == companion_id), None)
    if center is None:
        raise ClipError(STALE, 409)
    first = max(0, center - MAX_PARTS + 1)
    window = recordings[first:center + MAX_PARTS]
    items = []
    previous_end = None
    with closing(db.connect(cfg.index_db_path, integrity_check=False)) as conn:
        for i, recording in enumerate(window):
            item = dict(file_id=recording.file_id, companion_id=recording.companion_id,
                        filename=recording.path.name, gap_s=None)
            if i and recording.segment is not None and window[i - 1].segment is not None:
                item["sequence_jump"] = recording.segment != window[i - 1].segment + 1
            items.append(item)
            try:
                source = _source(cfg, recording)
            except ClipError as exc:
                item.update(error=str(exc))
                previous_end = None
                continue
            media = source.media
            if recording.start_ms is not None and previous_end is not None:
                item["gap_s"] = round((recording.start_ms - previous_end) / 1000, 3)
            # DJI continuations have no separately indexed capture time.
            start = recording.start_ms if recording.start_ms is not None else previous_end
            previous_end = None if start is None else start + media.duration_s * 1000
            markers = [] if recording.companion_id is not None else [
                dict(id=mid, time_s=seconds, note=note)
                for mid, seconds, note in conn.execute(
                    "SELECT id, time_s, note FROM video_markers WHERE sha256=? ORDER BY time_s, id",
                    (recording.digest,),
                )
            ]
            item.update(
                version=source.version, path=pathing.library_rel_key(cfg.library_root, recording.path),
                duration_s=media.duration_s, width=media.width, height=media.height,
                rate=str(media.rate), audio=media.audio, audio_error=media.audio_error,
                markers=markers,
            )
    return dict(sources=items, max_parts=MAX_PARTS, max_seconds=MAX_SECONDS,
                first=first, total=len(recordings))


def build_plan(cfg, request: ClipRequest) -> Plan:
    ranges = request.ranges
    if len(ranges) > 1 and not request.confirm_join:
        raise ClipError("Review the source order and confirm the join.")
    if any(part.end_s <= part.start_s for part in ranges):
        raise ClipError("Each out point must come after its in point.")
    if sum(part.end_s - part.start_s for part in ranges) > MAX_SECONDS + 0.001:
        raise ClipError("Choose a clip of 30 minutes or less.")
    recordings = _recordings(cfg, ranges[0].file_id)
    first = next((i for i, r in enumerate(recordings)
                  if (r.file_id, r.companion_id) == (ranges[0].file_id, ranges[0].companion_id)), -1)
    selected = recordings[first:first + len(ranges)]
    if first < 0 or len(selected) != len(ranges):
        raise ClipError(STALE, 409)
    cuts = []
    audio = False
    for index, (part, recording) in enumerate(zip(ranges, selected, strict=True)):
        if (recording.file_id, recording.companion_id) != (part.file_id, part.companion_id):
            raise ClipError("Choose consecutive recordings in flight order.", 409)
        source = _source(cfg, recording)
        if source.version != part.version:
            raise ClipError(STALE, 409)
        media = source.media
        if cuts and media.format_key != cuts[0].source.media.format_key:
            raise ClipError("Choose recordings with matching resolution and frame rate.")
        if request.include_audio and media.audio_error:
            raise ClipError(media.audio_error)
        audio |= media.audio and request.include_audio
        if part.end_s > media.duration_s + 0.00051 or part.start_s >= media.duration_s:
            raise ClipError("A cut point is outside the original recording.")
        if (index and part.start_s != 0) or (
            index < len(ranges) - 1 and abs(part.end_s - media.duration_s) > 0.00051
        ):
            raise ClipError("Only the first and last recordings can be trimmed at a join.")
        start, end = media.frame_at(part.start_s), media.frame_at(part.end_s)
        if end <= start:
            raise ClipError("Each selected part must contain at least one video frame.")
        cuts.append(Cut(source, start, end))
    plan = Plan(tuple(cuts), audio)
    if plan.duration_s > MAX_SECONDS:
        raise ClipError("Choose a clip of 30 minutes or less.")
    return plan


def check_plan(cfg, plan: Plan) -> None:
    """Revalidate both catalog membership and every path at the publication boundary."""
    expected = [cut.source.recording for cut in plan.cuts]
    records = _recordings(cfg, expected[0].file_id)
    if expected[0] not in records:
        raise ClipError(STALE, 409)
    index = records.index(expected[0])
    if records[index:index + len(expected)] != expected:
        raise ClipError(STALE, 409)
    try:
        for cut in plan.cuts:
            if file_ops.stamp(cut.source.recording.path) != cut.source.signature:
                raise ClipError(STALE, 409)
    except OSError as exc:
        raise ClipError(STALE, 409) from exc


def _discard(path: Path) -> None:
    # Never recursively remove a directory. Leave unexpected contents alone.
    with suppress(OSError):
        path.unlink(missing_ok=True)
        path.parent.rmdir()


def _export_root(cfg) -> Path:
    protected = [Path(p).resolve() for p in (cfg.library_root, cfg.inbox_path) if p]
    for base in (cfg.cache_dir or config.default_cache_dir(), tempfile.gettempdir()):
        folder = Path(base).resolve() / "geosorter-clip-exports"
        if folder.resolve() != folder or any(
            folder.is_relative_to(root) or root.is_relative_to(folder) for root in protected
        ):
            continue
        try:
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            continue
        # Recover abandoned files after a hard shutdown. The age exceeds the
        # render watchdog and normal download lifetime, even for other servers.
        for entry in folder.glob("export-*"):
            if not re.fullmatch(r"export-[a-f0-9]{32}", entry.name):
                continue
            with suppress(OSError):
                if entry.resolve() == entry and entry.stat().st_mtime < time.time() - 86400:
                    _discard(entry / "clip.mp4")
        return folder
    raise ClipError("Choose a temporary cache outside the library and inbox.", 409)


@dataclass(frozen=True)
class ClipFile:
    path: Path
    signature: tuple[int, ...]

    def available(self) -> bool:
        try:
            return file_ops.stamp(self.path) == self.signature
        except OSError:
            return False

    def discard(self) -> None:
        if self.available():
            _discard(self.path)


def render(cfg, job_id: str, plan: Plan, cancel: threading.Event,
           progress: Callable[[str, float], None]) -> ClipFile:
    """Hold verified originals through encoding and final catalog revalidation."""
    check_plan(cfg, plan)
    folder = _export_root(cfg) / f"export-{job_id}"
    clip_media.check_space(folder.parent, plan)
    folder.mkdir(mode=0o700)
    output = folder / "clip.mp4"
    try:
        with ExitStack() as stack:
            total = sum(cut.source.signature[2] for cut in plan.cuts)
            done = 0

            def on_bytes(count: int, _size: int) -> None:
                if cancel.is_set():
                    raise Cancelled()
                progress("Checking originals", 0.2 * (done + count) / max(total, 1))

            for cut in plan.cuts:
                source = cut.source
                recording = source.recording
                on_bytes(0, source.signature[2])
                original = stack.enter_context(
                    file_ops.verified_file(recording.path, progress=on_bytes)
                )
                if original.digest != recording.digest or original.signature != source.signature:
                    raise ClipError(STALE, 409)
                done += source.signature[2]
            progress("Encoding MP4", 0.2)
            clip_media.encode(plan, output, cancel, lambda p: progress("Encoding MP4", 0.2 + 0.78 * p))
            if cancel.is_set():
                raise Cancelled()
            progress("Verifying clip", 0.98)
            clip_media.verify(plan, output)
            check_plan(cfg, plan)
            return ClipFile(output, file_ops.stamp(output))
    except BaseException:
        _discard(output)
        raise
