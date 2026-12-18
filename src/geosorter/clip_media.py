"""CPU-only, frame-aligned MP4 rendering. Only decoded video and optional audio
enter the filter graph. Originals, playback proxies and annotations are never
used as output paths.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .clip_export import Plan


class ClipError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Media:
    width: int
    height: int
    rate: Fraction
    frames: int
    audio: bool
    audio_error: str | None

    @property
    def duration_s(self) -> float:
        return float(self.frames / self.rate)

    @property
    def format_key(self):
        return self.width, self.height, self.rate

    def frame_at(self, seconds: float) -> int:
        return min(self.frames, math.floor(seconds * float(self.rate) + 0.5))


_PROBES = threading.BoundedSemaphore(2)
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MOV = ["-protocol_whitelist", "file", "-f", "mov"]
_SAMPLE_RATE = 48_000


def _read_info(path: Path) -> dict:
    with _PROBES:
        try:
            result = subprocess.run(
                ["ffprobe", "-v", "error", *_MOV, "-show_streams", "-show_format",
                 "-show_chapters", "-of", "json", str(path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=15, check=True, creationflags=_HIDDEN,
            )
            return json.loads(result.stdout)
        except FileNotFoundError as exc:
            raise ClipError("Install ffprobe to inspect recordings.", 503) from exc
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise ClipError("ffprobe could not read this recording. Check the file and drive.") from exc


def _media(info: dict) -> Media:
    streams = info["streams"]
    # DJI MOV/MP4 files can contain a JPEG cover as a second video stream.
    # Match FFmpeg's uppercase V stream specifier, which excludes cover art.
    video = [s for s in streams if s["codec_type"] == "video"
             and not s.get("disposition", {}).get("attached_pic")
             and not s.get("disposition", {}).get("timed_thumbnails")]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    if len(video) != 1 or video[0].get("codec_name") not in ("h264", "hevc"):
        raise ClipError("Choose a recording with one H.264 or HEVC video track.")
    v = video[0]
    if (v.get("color_transfer") in ("smpte2084", "arib-std-b67")
            or v.get("color_primaries") == "bt2020"
            or v.get("pix_fmt") not in ("yuv420p", "yuvj420p")
            or any("DOVI" in d.get("side_data_type", "") for d in v.get("side_data_list", []))):
        raise ClipError("Choose 8-bit SDR video. HDR and 10-bit recordings are unsupported.")
    width, height = int(v["width"]), int(v["height"])
    if (min(width, height) <= 0 or width % 2 or height % 2
            or max(width, height) > 8192 or width * height > 8192 * 4320
            or v.get("sample_aspect_ratio", "1:1") not in ("1:1", "N/A", "0:1")
            or v.get("field_order", "unknown") not in ("progressive", "unknown")
            or any(d.get("rotation", 0) for d in v.get("side_data_list", []))):
        raise ClipError("Choose unrotated progressive video with even dimensions and square pixels.")
    rate = Fraction(v["avg_frame_rate"])
    frames = int(v["nb_frames"])
    if (not 1 <= rate <= 120 or frames < 1 or rate != Fraction(v["r_frame_rate"])
            or abs(float(v["duration"]) * float(rate) - frames) > 0.1
            or abs(float(v.get("start_time", 0))) > 0.001):
        raise ClipError("Choose constant-frame-rate video (1–120 fps) starting at zero.")
    audio_error = None
    if audio and (len(audio) != 1 or audio[0].get("channels") not in (1, 2)
                  or audio[0].get("codec_name") not in ("aac", "mp3", "pcm_s16le", "pcm_s24le")
                  or abs(float(audio[0].get("start_time", 0))) > 0.025
                  or abs(float(audio[0].get("duration", 0)) - frames / float(rate)) > 0.1):
        audio_error = "Audio must be a single synchronized mono or stereo track. Turn off audio to export."
    return Media(width, height, rate, frames, bool(audio), audio_error)


@lru_cache(maxsize=128)
def probe(path: Path, signature: tuple[int, ...]) -> Media:
    """Reuse a recent preflight only for the same file identity and timestamps."""
    try:
        return _media(_read_info(path))
    except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
        raise ClipError("Cannot determine a reliable frame rate and duration for this recording.") from exc


def _command(plan: Plan, output: Path) -> list[str]:
    """Accurate input seeks avoid decoding hours of footage before a short cut.

    Trim in frame/sample units after seeking. Concatenate picture and sound
    separately so the concat filter cannot pad a shorter track at every join.
    Rebuild the final time bases from continuous frame and sample counters.
    """
    rate = plan.cuts[0].source.media.rate
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-n",
           "-nostats", "-progress", "pipe:1", "-filter_complex_threads", "2"]
    filters = []
    total_frames = 0
    for i, cut in enumerate(plan.cuts):
        start = float(cut.start_frame / rate)
        # Give the decoder a little tail for audio resampling and B frames.
        read_time = float(cut.frames / rate) + 0.25
        cmd.extend(["-threads", "2", "-ss", f"{start:.9f}", "-t", f"{read_time:.9f}",
                    *_MOV, "-i", str(cut.source.recording.path)])
        filters.append(f"[{i}:V:0]trim=end_frame={cut.frames},setpts=PTS-STARTPTS,"
                       f"setsar=1,format=yuv420p[v{i}]")
        if plan.audio:
            # Round cumulative boundaries, avoiding sample drift at 30000/1001.
            samples = (round((total_frames + cut.frames) * _SAMPLE_RATE / rate)
                       - round(total_frames * _SAMPLE_RATE / rate))
            audio = (f"[{i}:a:0]aresample={_SAMPLE_RATE},aformat=channel_layouts=stereo,apad"
                     if cut.source.media.audio else f"anullsrc=r={_SAMPLE_RATE}:cl=stereo")
            filters.append(f"{audio},atrim=end_sample={samples},asetpts=PTS-STARTPTS[a{i}]")
        total_frames += cut.frames
    count = len(plan.cuts)
    video_inputs = "".join(f"[v{i}]" for i in range(count))
    filters.append(f"{video_inputs}concat=n={count}:v=1:a=0,"
                   f"settb=expr={rate.denominator}/{rate.numerator},setpts=N[outv]")
    if plan.audio:
        audio_inputs = "".join(f"[a{i}]" for i in range(count))
        filters.append(f"{audio_inputs}concat=n={count}:v=0:a=1,asetpts=N/SR/TB[outa]")
    cmd.extend(["-filter_complex", ";".join(filters), "-map", "[outv]"])
    if plan.audio:
        cmd.extend(["-map", "[outa]", "-c:a", "aac", "-b:a", "192k", "-ar", str(_SAMPLE_RATE)])
    cmd.extend(["-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
                "-sn", "-dn", "-write_tmcd", "0", "-c:v", "libx264", "-threads", "4",
                "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(rate),
                "-movflags", "+faststart", "-f", "mp4", str(output)])
    return cmd


def check_space(folder: Path, plan: Plan | None = None) -> None:
    # Reserve padding for the MP4 index and other apps. Variable-rate encoding
    # can exceed the estimate, so also check actual free space while rendering.
    required = 128 * 1024**2
    if plan is not None:
        media = plan.cuts[0].source.media
        required += int(plan.frames * media.width * media.height * 0.025 + plan.duration_s * 24_000)
    if shutil.disk_usage(folder).free < required:
        raise ClipError("Not enough temporary disk space. Free space or shorten the clip.", 507)


def encode(plan: Plan, output: Path, cancel: threading.Event, progress: Callable[[float], None]) -> None:
    try:
        proc = subprocess.Popen(
            _command(plan, output), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=_HIDDEN,
        )
    except OSError as exc:
        raise ClipError("Could not start FFmpeg. Check the installation.", 503) from exc

    def report():
        for line in proc.stdout:
            if line.startswith(b"out_time_us="):
                value = line.partition(b"=")[2].strip()
                if value.isdigit():
                    progress(min(1.0, int(value) / 1_000_000 / plan.duration_s))

    with proc:
        reader = threading.Thread(target=report, daemon=True)
        reader.start()
        deadline = time.monotonic() + max(180, plan.duration_s * 30)
        try:
            while proc.poll() is None:
                if cancel.wait(0.2):
                    raise Cancelled()
                if time.monotonic() >= deadline:
                    raise ClipError("Encoding timed out. Try a shorter clip.")
                check_space(output.parent)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            reader.join()
        if proc.returncode:
            raise ClipError("FFmpeg could not encode the clip. Check the recordings and available space.")


def verify(plan: Plan, output: Path) -> None:
    """Fail closed before the job exposes any file to the download route."""
    info = _read_info(output)
    try:
        streams = info["streams"]
        video = streams[0]
        expected = plan.cuts[0].source.media
        valid = (
            len(streams) == 1 + int(plan.audio)
            and video["codec_name"] == "h264" and video["pix_fmt"] == "yuv420p"
            and (video["width"], video["height"]) == (expected.width, expected.height)
            and int(video["nb_frames"]) == plan.frames
            and Fraction(video["avg_frame_rate"]) == expected.rate
            and abs(float(video["duration"]) - plan.duration_s) < 0.001
            and abs(float(info["format"]["duration"]) - plan.duration_s) < 0.025
            and not info.get("chapters")
        )
        if plan.audio:
            audio = streams[1]
            valid &= (audio["codec_name"] == "aac"
                      and abs(float(audio["start_time"])) < 0.025
                      and abs(float(audio["duration"]) - plan.duration_s) < 0.025)
        for stream in [*streams, info["format"]]:
            valid &= not any(
                key.lower() not in {"encoder", "major_brand", "minor_version", "compatible_brands",
                                    "language", "handler_name", "vendor_id"}
                for key in stream.get("tags", {})
            )
    except (IndexError, KeyError, TypeError, ValueError, ZeroDivisionError):
        valid = False
    if not valid:
        raise ClipError("The encoded clip did not pass stream and duration checks. Try different cut points.")
