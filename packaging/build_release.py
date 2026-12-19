"""Reproducible Windows candidate build. Run with uv run --group release."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

from release_evidence import write_template

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "output" / "release-build"
CACHE = BUILD / "downloads"
MANIFEST = json.loads((ROOT / "packaging/dependencies.json").read_text())


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def source_inventory():
    files = [ROOT / name for name in (
        "pyproject.toml", "uv.lock", "LICENSE", "frontend/package.json",
        "frontend/package-lock.json", "frontend/vite.config.ts", "frontend/index.html",
    )]
    files += [p for p in (ROOT / "frontend/src").rglob("*") if p.is_file()]
    files += [p for p in (ROOT / "src/geosorter").rglob("*")
              if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    files += [p for p in (ROOT / "packaging").rglob("*")
              if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    return {str(p.relative_to(ROOT)).replace("\\", "/"): digest(p) for p in sorted(files)}


def archive_path(item):
    folder = BUILD / "ffmpeg" if "builder" in item else CACHE
    return folder / item["file"]


def download(item):
    CACHE.mkdir(parents=True, exist_ok=True)
    target = archive_path(item)
    if target.exists() and digest(target) == item["sha256"]:
        return target
    if "builder" in item:
        raise RuntimeError(
            f"Missing or unreviewed {target.name}. Run python3 {item['builder']} on Linux "
            "and copy the verified pair to output/release-build/ffmpeg. See docs/windows-preview-release.md."
        )
    request = urllib.request.Request(item["url"], headers={"User-Agent": "GeoSorter-release-build"})
    stage = target.with_suffix(target.suffix + ".partial")
    with urllib.request.urlopen(request, timeout=120) as response, stage.open("wb") as out:
        shutil.copyfileobj(response, out)
    if digest(stage) != item["sha256"]:
        raise RuntimeError(f"Checksum mismatch: {item['name']}. Refusing to build.")
    stage.replace(target)
    print(f"Verified {item['file']}", flush=True)
    return target


def licenses(bundle):
    dest = bundle / "third-party"
    packages = {}
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata["Name"]
        packages[name] = distribution.version
        for file in distribution.files or []:
            if any(part.lower().startswith(("license", "copying", "notice")) for part in file.parts):
                source = Path(distribution.locate_file(file))
                if source.is_file():
                    target = dest / "python" / name / str(file).replace("/", "_").replace("\\", "_")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
    modules = ROOT / "frontend/node_modules"
    for source in modules.rglob("*"):
        if source.is_file() and source.name.lower().startswith(("license", "copying", "notice")):
            target = dest / "frontend" / source.relative_to(modules)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    return packages


def prepare_tools():
    """Extract the pinned complete tool distributions for tests and packaging."""
    for item in MANIFEST["artifacts"]:
        if item["name"] not in ("ffmpeg", "exiftool"):
            continue
        dest = BUILD / "tools" / item["name"]
        # Reuse only a byte-for-byte match for the pinned archive; otherwise stop.
        reuse = dest.exists()
        dest.mkdir(parents=True, exist_ok=True)
        expected_files = set()
        with zipfile.ZipFile(archive_path(item)) as archive:
            for info in archive.infolist():
                parts = Path(info.filename).parts
                if item["name"] == "ffmpeg" or (item["name"] == "exiftool" and parts[0].startswith("exiftool-")):
                    parts = parts[1:]
                if not parts or info.is_dir():
                    continue
                relative = Path(*parts)
                if relative.name == "exiftool(-k).exe":
                    relative = relative.with_name("exiftool.exe")
                if relative.is_absolute() or ".." in relative.parts:
                    raise RuntimeError("Invalid dependency archive path")
                target = dest / relative
                expected_files.add(relative)
                if reuse:
                    with archive.open(info) as source:
                        expected = hashlib.file_digest(source, "sha256").hexdigest()
                    if not target.is_file() or digest(target) != expected:
                        raise RuntimeError(f"Stale or modified tool file: {target}. Build into a fresh tools directory.")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)
        actual_files = {p.relative_to(dest) for p in dest.rglob("*") if p.is_file()}
        if actual_files != expected_files:
            raise RuntimeError(f"Unexpected files in {dest}. Build into a fresh tools directory.")


def ffmpeg_build_info():
    tools = BUILD / "tools/ffmpeg"
    pin = next(item for item in MANIFEST["artifacts"] if item["name"] == "ffmpeg")

    def run(name, *args):
        return subprocess.check_output(
            [str(tools / "bin" / (name + ".exe")), *args], text=True, encoding="utf-8", timeout=30
        )

    reports = []
    for name in ("ffmpeg", "ffprobe"):
        if digest(tools / "bin" / (name + ".exe")) != pin["executables"][name]:
            raise RuntimeError(f"Unexpected {name} executable")
        version = run(name, "-version")
        if not version.startswith(f"{name} version {pin['version']}-geosorter "):
            raise RuntimeError(f"Wrong {name} build")
        reports += [version, run(name, "-hide_banner", "-L")]
    for option, features in (
        ("-encoders", ("libx264", "h264_nvenc", "aac", "mjpeg")),
        ("-decoders", ("h264", "hevc", "aac")),
        ("-filters", ("scale_cuda",)),
        ("-hwaccels", ("cuda",)),
    ):
        available = run("ffmpeg", "-hide_banner", option).split()
        for feature in features:
            if feature not in available:
                raise RuntimeError(f"FFmpeg {option} missing {feature}")
    return "\n".join(reports) + "\n" + (tools / "README.txt").read_text(encoding="utf-8")


def compile_installer(bundle, version, iscc):
    """Compile the installer from the exact folder used for the portable ZIP."""
    if not iscc.is_file():
        installer = download(next(item for item in MANIFEST["artifacts"] if item["name"] == "inno"))
        subprocess.run([str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/PORTABLE=1",
                        "/NOICONS", f"/DIR={BUILD / 'inno'}"], check=True)
    subprocess.run([str(iscc), f"/DAppVersion={version}", f"/DBundleDir={bundle}",
                    str(ROOT / "packaging/GeoSorter.iss")], check=True)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--download-only", action="store_true")
    mode.add_argument("--prepare-tools-only", action="store_true",
                      help="Download, verify and extract runtime tools without building the application.")
    parser.add_argument("--iscc", type=Path)
    args = parser.parse_args()
    artifacts = [item for item in MANIFEST["artifacts"]
                 if not args.prepare_tools_only or item["name"] in ("ffmpeg", "ffmpeg-source", "exiftool")]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, artifacts))
    if args.download_only:
        return
    if os.name != "nt":
        raise RuntimeError("Build Windows releases on Windows.")
    prepare_tools()
    if args.prepare_tools_only:
        print(f"Runtime tools prepared: {BUILD / 'tools'}")
        return
    if (Path(sys.base_prefix) / "conda-meta").exists():
        raise RuntimeError("Build with standard CPython, not a Conda-backed virtual environment (native DLL collection differs).")
    # All required platform binaries are in the lockfile. No lifecycle scripts are needed.
    subprocess.run([shutil.which("npm.cmd"), "--prefix", "frontend", "ci", "--ignore-scripts"],
                   cwd=ROOT, check=True)
    subprocess.run([shutil.which("npm.cmd"), "--prefix", "frontend", "run", "build"], cwd=ROOT, check=True)
    sources = source_inventory()
    build_info = ffmpeg_build_info()
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(BUILD / "dist"),
                    "--workpath", str(BUILD / "pyinstaller"), str(ROOT / "packaging/GeoSorter.spec")], cwd=ROOT, check=True)
    bundle = BUILD / "dist/GeoSorter"
    from geosorter import __version__
    tag = os.environ.get("GITHUB_REF_NAME", "")
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and tag != "v" + __version__:
        raise RuntimeError("Release tag must match the application version.")
    packages = licenses(bundle)
    smoke = BUILD / "smoke.json"
    smoke.unlink(missing_ok=True)  # require new results from this executable
    env = os.environ.copy()
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    subprocess.run([str(bundle / "GeoSorter.exe"), "--smoke-test", str(smoke)], env=env, check=True, timeout=90)
    if sources != source_inventory():
        raise RuntimeError("Build inputs changed during packaging. Rebuild the candidate.")
    shutil.copy2(ROOT / "packaging/THIRD_PARTY_NOTICES.md", bundle)
    shutil.copy2(ROOT / "LICENSE", bundle)
    release = ROOT / "output/releases"
    release.mkdir(parents=True, exist_ok=True)
    manifest = {**MANIFEST, "version": __version__, "python_packages": packages,
                "build_input_sha256": hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
                "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                "working_tree_dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip()),
                "media_tool_sha256": {
                    name: digest(BUILD / f"tools/ffmpeg/bin/{name}.exe")
                    for name in ("ffmpeg", "ffprobe")
                },
                "acceptance_record": "See the separate hash-bound acceptance record for this candidate.",
                "smoke": json.loads(smoke.read_text()), "clean_machine_acceptance": "NOT RUN",
                "redistribution_source_review": "See the source ZIP and the acceptance record for this build."}
    (bundle / "release-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    shutil.copy2(bundle / "release-manifest.json", release)
    (release / "ffmpeg-build-info.txt").write_text(build_info, encoding="utf-8")
    for artifact in MANIFEST["artifacts"]:
        if artifact["name"] in ("exiftool-source", "ffmpeg-source"):
            shutil.copy2(archive_path(artifact), release)
    shutil.make_archive(str(release / f"GeoSorter-{__version__}-windows-x64"), "zip", bundle.parent, bundle.name)
    iscc = args.iscc or Path(shutil.which("ISCC") or BUILD / "inno/ISCC.exe")
    compile_installer(bundle, __version__, iscc)
    write_template(release)
    print(f"Candidate artifacts: {release}")


if __name__ == "__main__":
    main()
