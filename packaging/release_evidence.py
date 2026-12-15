"""Check immutable candidate files, then require separate evidence for distribution.

The embedded manifest describes build-time checks only. Subsequent Windows
acceptance and source review must refer to the hashes of those exact binaries.
Rebuilding the installer invalidates the review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = "acceptance-template.json"
CHECKS = (
    "clean_windows_11_installer",
    "clean_windows_11_zip",
    "existing_install_upgrade",
    "installer_while_running",
    "uninstall_reinstall",
    "native_dialogs_and_tray",
    "h264_hevc_seek_fullscreen_offline",
    "corresponding_source_review",
)
SMOKE = {"exiftool", "ffmpeg", "ffprobe", "download certificates"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _zip_hashes(archive, prefix="", *, skip=None):
    files = {}
    for entry in archive.infolist():
        if entry.is_dir() or not entry.filename.startswith(prefix) or entry.filename == skip:
            continue
        name = entry.filename[len(prefix):]
        _require(name.lower() not in {f.lower() for f in files}, f"Duplicate {name} in archive")
        _require(entry.file_size, f"Empty archive member {name}")
        with archive.open(entry) as stream:
            files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return files


def _check_ffmpeg(directory, dependencies, build_info):
    """Bind both executable hashes, the entire runtime and the rebuild recipe."""
    binary = dependencies["ffmpeg"]
    source = dependencies["ffmpeg-source"]
    sources = directory / source["file"]
    _require(source["file"] == binary["source"], "Wrong source package name")
    _require(digest(sources) == source["sha256"], "Wrong FFmpeg source ZIP")
    recipe = ROOT / "packaging/ffmpeg"
    inputs = _read(recipe / "sources.json")["inputs"]
    with zipfile.ZipFile(sources) as archive:
        info = json.loads(archive.read("inventory.json"))
        members = _zip_hashes(archive, skip="inventory.json")
        _require(members == info["source_files"], "Source inventory differs from ZIP")
        _require(info["version"] == binary["version"] == source["version"], "Wrong FFmpeg version")
        _require(info["binary_archive_sha256"] == binary["sha256"], "Wrong binary archive")
        _require(info["inputs"] == inputs and not info["patches"], "Check sources and patches")
        _require(inputs["ffmpeg"]["revision"] == source["revision"], "Wrong FFmpeg revision")
        _require(info["license"] == binary["license"] == "GPL-3.0-or-later", "Wrong tool license")
        files = {f"build-scripts/{file}": recipe / file
                 for file in ("build.py", "build.sh", "Dockerfile", "sources.json")}
        files["build-scripts/GeoSorter.iss"] = ROOT / "packaging/GeoSorter.iss"
        files["README.md"] = recipe / "README.md"
        files["notices/GeoSorter-LICENSE.txt"] = ROOT / "LICENSE"
        for name, local in files.items():
            content = local.read_bytes().replace(b"\r\n", b"\n")
            _require(archive.read(name) == content, f"Build material differs from checkout: {name}")
        libraries = info["linked_libraries"]
        _require(set(libraries) == set(inputs) - {"ffmpeg"}, "Missing library in inventory")
        for key, item in inputs.items():
            path = "sources/" + item["file"]
            _require(members.get(path) == item["sha256"], f"Missing or wrong source for {key}")
            if key != "ffmpeg":
                lib = libraries[key]
                _require(lib["source"] == path, f"Missing library source for {key}")
                _require(lib["notice"].startswith("notices/") and lib["notice"] in members,
                         f"Missing notice for {key}")
        config = archive.read("config/config.h").decode().splitlines()
        flags = re.findall(r"^configuration: (.+)$", build_info, re.MULTILINE)
        _require(len(flags) == 2 and flags[0] == flags[1] and
                 f'#define FFMPEG_CONFIGURATION "{flags[0]}"' in config,
                 "FFmpeg and FFprobe must match the supplied build configuration")
        _require({"#define CONFIG_NONFREE 0", "#define CONFIG_GPLV3 1",
                  "#define CONFIG_LIBX264 1", "#define CONFIG_ZLIB 1",
                  "#define CONFIG_FFNVCODEC 1"} <= set(config), "Review FFmpeg configuration")
        _require("config/toolchain.tsv" in members, "Missing toolchain manifest")
        # Every notice must travel with the tools, including the header-only interfaces.
        expected = {p: value for p, value in members.items() if p.startswith("notices/")}
        expected["LICENSE"] = members["notices/ffmpeg/COPYING.GPLv3"]
        expected["README.txt"] = members["README.md"]
        for tool in ("ffmpeg", "ffprobe"):
            expected[f"bin/{tool}.exe"] = binary["executables"][tool]
        _require(info["binary_files"] == expected, "Wrong FFmpeg runtime inventory")
        return expected


def candidate(directory, *, pins=None):
    """Check the contents and return an unfilled review bound to this build."""
    manifest = _read(directory / "release-manifest.json")
    if pins is None:
        pins = _read(ROOT / "packaging/dependencies.json")["artifacts"]
    _require(manifest["artifacts"] == pins, "Dependency pins differ from this checkout")
    dependencies = {item["name"]: item for item in pins}
    version = manifest["version"]
    _require(re.fullmatch(r"\d+\.\d+\.\d+", version), "Invalid candidate version")
    _require(re.fullmatch(r"[0-9a-f]{40}", manifest["git_commit"]), "Invalid Git revision")
    checks = manifest["smoke"]
    _require(
        {item["name"] for item in checks} >= SMOKE and all(item["ok"] is True for item in checks),
        "Bundled smoke checks are missing or failed",
    )
    base = f"GeoSorter-{version}-windows-x64"
    paths = [
        directory / name
        for name in (
            f"{base}-Setup.exe",
            f"{base}.zip",
            "release-manifest.json",
            "ffmpeg-build-info.txt",
        )
    ]
    build_info = paths[3].read_text(encoding="utf-8")
    expected = _check_ffmpeg(directory, dependencies, build_info)
    _require(manifest["media_tool_sha256"] == dependencies["ffmpeg"]["executables"],
             "FFmpeg hashes differ from reviewed executables")
    with zipfile.ZipFile(paths[1]) as bundle:
        _require(
            bundle.read("GeoSorter/release-manifest.json") == paths[2].read_bytes(),
            "ZIP and external manifests differ",
        )
        _require(bundle.getinfo("GeoSorter/GeoSorter.exe").file_size > 0, "Missing application")
        if "authenticode" in manifest:
            signed = manifest["authenticode"]
            _require(re.fullmatch(r"[a-f0-9]{64}", signed["publisher_sha256"]), "Invalid publisher digest")
            with bundle.open("GeoSorter/GeoSorter.exe") as stream:
                _require(hashlib.file_digest(stream, "sha256").hexdigest() == signed["app_sha256"],
                         "Signed application digest differs from ZIP")
        runtime = _zip_hashes(bundle, "GeoSorter/_internal/tools/ffmpeg/")
        _require(runtime == expected, "Packaged FFmpeg binaries or notices differ from sources")
    for kind in ("ffmpeg-source", "exiftool-source"):
        item = dependencies[kind]
        source = directory / item["file"]
        _require(digest(source) == item["sha256"], f"Wrong source archive for {kind}")
        paths.append(source)
    _require(
        all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in paths),
        "Missing or empty release file",
    )
    return {
        "version": version,
        "git_commit": manifest["git_commit"],
        "candidate_sha256": {p.name: digest(p) for p in paths},
        "checks": {key: {"status": "PENDING", "reviewer": "", "evidence": ""} for key in CHECKS},
        "ffmpeg_build_materials": {
            "file": dependencies["ffmpeg-source"]["file"],
            "archive_sha256": dependencies["ffmpeg-source"]["sha256"],
            "binary_archive_sha256": dependencies["ffmpeg"]["sha256"],
            "executables": dependencies["ffmpeg"]["executables"],
            "configured_libraries": sorted(set(_read(ROOT / "packaging/ffmpeg/sources.json")["inputs"]) - {"ffmpeg"}),
        },
    }


def write_template(directory, *, pins=None):
    template = candidate(directory, pins=pins)
    (directory / TEMPLATE).write_text(json.dumps(template, indent=2) + "\n", encoding="utf-8")
    names = sorted([*template["candidate_sha256"], TEMPLATE])
    unexpected = {p.name for p in directory.iterdir()} - {*names, "SHA256SUMS.txt"}
    _require(not unexpected, f"Unexpected files in release directory: {sorted(unexpected)}")
    (directory / "SHA256SUMS.txt").write_text(
        "".join(f"{digest(directory / name)}  {name}\n" for name in names),
        encoding="utf-8",
        newline="\n",
    )


def check_candidate(directory, *, commit=None, pins=None):
    expected = candidate(directory, pins=pins)
    _require(_read(directory / TEMPLATE) == expected, "Candidate files changed after packaging")
    hashes = {**expected["candidate_sha256"], TEMPLATE: digest(directory / TEMPLATE)}
    names = {p.name for p in directory.iterdir()}
    _require(names == {*hashes, "SHA256SUMS.txt"}, "Unexpected or missing candidate files")
    sums = (directory / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    _require(sums == [f"{hashes[name]}  {name}" for name in sorted(hashes)], "Checksums differ")
    if commit is not None:
        _require(expected["git_commit"] == commit, "Candidate was built from a different commit")
        _require(
            _read(directory / "release-manifest.json")["working_tree_dirty"] is False,
            "Candidate was built from a modified working tree",
        )
    return expected


def check_distribution(directory, evidence, materials=None, *, pins=None, commit=None):
    expected = check_candidate(directory, pins=pins, commit=commit)
    _require(
        _read(directory / "release-manifest.json")["working_tree_dirty"] is False,
        "A modified checkout cannot be approved for distribution",
    )
    _require(evidence, "Provide a completed --evidence record")
    record = _read(evidence)
    for key in ("version", "git_commit", "candidate_sha256"):
        _require(record[key] == expected[key], f"Acceptance is for a different build ({key})")
    for name in CHECKS:
        row = record["checks"][name]
        _require(
            row["status"] == "PASS" and row["reviewer"].strip() and row["evidence"].strip(),
            f"Missing acceptance evidence for {name}",
        )
    reviewed = expected["ffmpeg_build_materials"]
    _require(record["ffmpeg_build_materials"] == reviewed, "Source review is for a different build")
    if materials is not None:
        _require(digest(materials) == reviewed["archive_sha256"], "FFmpeg materials checksum differs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--candidate-only",
        action="store_true",
        help="Check a build for draft storage only. Does not approve distribution.",
    )
    parser.add_argument("--commit")
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--materials", type=Path, help="Optional duplicate of the included source ZIP")
    args = parser.parse_args()
    try:
        if args.candidate_only:
            check_candidate(args.directory, commit=args.commit)
            print("Draft candidate integrity passed. Distribution has not been approved.")
        else:
            check_distribution(args.directory, args.evidence, args.materials, commit=args.commit)
            print("Candidate hashes, supplied evidence and materials match. No files published.")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Release check failed: {exc}\n")


if __name__ == "__main__":
    main()
