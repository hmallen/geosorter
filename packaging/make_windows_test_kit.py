"""Create a self-contained, hash-bound Windows 11 test kit. Never runs Setup."""

from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import zipfile
from pathlib import Path

from release_evidence import ROOT, check_candidate, digest

GUIDE = ROOT / "packaging/windows-test-kit"


def make_media(ffmpeg, media):
    """Two six-second videos, including HEVC, GPS sidecars and an unlocated still."""
    media.mkdir()

    def run(*args):
        subprocess.run(
            [str(ffmpeg), "-v", "error", "-nostdin", *args], check=True, timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    source = ROOT / "tests/fixtures/media/h265_tiny.mp4"
    first = media / "DJI_0001.MP4"
    second = media / "DJI_0002.MP4"
    run(
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=6",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
        "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-movflags", "+faststart", "-metadata", "creation_time=2024-07-04T15:15:00Z", first,
    )
    run(
        "-stream_loop", "5", "-i", source, "-map", "0:v:0", "-map_metadata", "-1",
        "-c:v", "copy", "-movflags", "+faststart",
        "-metadata", "creation_time=2024-07-04T15:15:06Z", second,
    )
    for i, video in enumerate((first, second)):
        records = []
        for s in range(6):
            records.append(
                f"{s + 1}\n00:00:0{s},000 --> 00:00:0{s + 1},000\n"
                f"[latitude: {40.015 + 0.0001 * (i * 6 + s):.4f}] "
                "[longitude: -105.2700] [rel_alt: 15.0]\n\n"
            )
        video.with_suffix(".SRT").write_text("".join(records), newline="\n", encoding="utf-8")
    run("-i", first, "-frames:v", "1", "-map_metadata", "-1", media / "DJI_0003.JPG")


def create(candidate, dest, *, commit=None):
    record = check_candidate(candidate, commit=commit)
    build = json.loads((candidate / "release-manifest.json").read_bytes())
    ffmpeg = ROOT / "output/release-build/tools/ffmpeg/bin/ffmpeg.exe"
    if digest(ffmpeg) != record["ffmpeg_build_materials"]["executables"]["ffmpeg"]:
        raise ValueError("Use the reviewed Windows media tools to create the fixtures.")
    dest.mkdir(exist_ok=True, parents=True)
    label = "rehearsal" if build["working_tree_dirty"] else "candidate"
    stem = f"GeoSorter-{record['version']}-windows-x64"
    archive_id = record["candidate_sha256"][f"{stem}.zip"][:12]
    target = dest / f"GeoSorter-{record['version']}-Windows-11-{label}-{archive_id}.zip"
    with tempfile.TemporaryDirectory(prefix="geosorter-kit-") as work:
        stage = Path(work)
        make_media(ffmpeg, stage / "media")
        files = {p.name: p for p in (GUIDE / "README.md", GUIDE / "Test-GeoSorter.ps1")}
        for folder, name in ((candidate, "candidate"), (stage / "media", "media")):
            for path in folder.iterdir():
                files[name + "/" + path.name] = path
        index = {
            "version": build["version"], "kind": label, "git_commit": build["git_commit"],
            "app_zip": f"{stem}.zip", "source": record["ffmpeg_build_materials"]["file"],
            "hashes": {name: digest(path) for name, path in sorted(files.items())},
        }
        temp = stage / "kit.zip"
        with zipfile.ZipFile(temp, "x", zipfile.ZIP_STORED) as kit:
            for name, path in sorted(files.items()):
                kit.write(path, name)
            kit.writestr("kit.json", json.dumps(index, indent=2) + "\n")
        check_candidate(candidate, commit=commit)
        with zipfile.ZipFile(temp) as kit:
            if kit.testzip() is not None:
                raise ValueError("Invalid test kit")
        # The .zip and its checksum are kept out of the candidate asset set.
        with target.open("xb") as out, temp.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                out.write(block)
    target.with_suffix(".zip.sha256").write_text(
        f"{digest(target)}  {target.name}\n", encoding="ascii", newline="\n"
    )
    print(f"Created {label} kit at {target}. Acceptance is pending.")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "output/desktop-qa")
    parser.add_argument("--commit", help="Require a clean candidate built from this commit.")
    args = parser.parse_args()
    create(args.candidate, args.output, commit=args.commit)
