"""Build the Windows media tools and their standalone corresponding-source ZIP."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
EXTRACTED = HERE.name == "build-scripts"
DEFAULT = Path("rebuilt" if EXTRACTED else "output/release-build/ffmpeg")
SCRIPTS = ("build.py", "build.sh", "Dockerfile", "sources.json")
RECIPE = json.loads((HERE / "sources.json").read_bytes())
PREFIX = "GeoSorter-FFmpeg-" + RECIPE["version"]
NOTICES = {
    "ffmpeg": "notices/ffmpeg/COPYING.GPLv3",
    "libx264": "notices/libx264/COPYING",
    "zlib": "notices/zlib/LICENSE",
    "ffnvcodec": "notices/ffnvcodec.txt",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def table(files):
    return {name: sha(data) for name, data in sorted(files.items())}


def canonical(path):
    # A Windows checkout and a Linux runner must produce the same archives.
    return path.read_bytes().replace(b"\r\n", b"\n")


def write_zip(path, files):
    # Fixed names, metadata and stored members make the digest independent of
    # filesystem timestamps, build order and the host Python's zlib version.
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED) as output:
        for name, content in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            output.writestr(info, content)
    return sha(path.read_bytes())


def scripts():
    files = {name: canonical(HERE / name) for name in SCRIPTS}
    files["GeoSorter.iss"] = canonical((HERE if EXTRACTED else HERE.parent) / "GeoSorter.iss")
    return files


def fetch_sources(folder):
    for item in RECIPE["inputs"].values():
        target = folder / item["file"]
        if target.parent != folder:
            raise ValueError("Unexpected archive filename")
        if EXTRACTED:
            shutil.copyfile(HERE.parent / "sources" / item["file"], target)
        else:
            print("Fetching", item["file"], flush=True)
            with urllib.request.urlopen(item["url"], timeout=120) as response:
                with target.open("xb") as stream:
                    shutil.copyfileobj(response, stream)
        if sha(target.read_bytes()) != item["sha256"]:
            raise ValueError(f"Source digest differs for {target.name}")


def build(folder, image, jobs):
    inputs = folder / "sources"
    recipe = folder / "build-scripts"
    output = folder / "out"
    for path in (inputs, recipe, output):
        path.mkdir()
    for name, data in scripts().items():
        (recipe / name).write_bytes(data)
    fetch_sources(inputs)
    if not image:
        image_file = folder / "image.id"
        subprocess.run(
            ["docker", "build", "--platform", "linux/amd64", "--iidfile", str(image_file), "-"],
            input=(recipe / "Dockerfile").read_bytes(),
            check=True,
        )
        image = image_file.read_text().strip()
    print("Build image", image, flush=True)
    subprocess.run(
        [
            "docker", "run", "--rm", "--pull=never", "--network=none",
            "--platform", "linux/amd64", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user", f"{os.getuid()}:{os.getgid()}", "--env", f"JOBS={jobs}",
            "-v", f"{inputs}:/sources:ro", "-v", f"{recipe}:/scripts:ro", "-v", f"{output}:/out",
            image, "bash", "/scripts/build.sh",
        ],
        check=True,
    )


def notices(folder):
    result = {}
    for key, item in RECIPE["inputs"].items():
        with tarfile.open(folder / "sources" / item["file"]) as archive:
            members = {
                entry.name.partition("/")[2]: entry for entry in archive if entry.isfile()
            }

            def data(name):
                return archive.extractfile(members[name]).read()

            if key == "ffmpeg":
                for name in ("COPYING.GPLv2", "COPYING.GPLv3", "COPYING.LGPLv2.1",
                             "COPYING.LGPLv3", "CREDITS", "LICENSE.md"):
                    result["notices/ffmpeg/" + name] = data(name)
            elif key == "libx264":
                result[NOTICES[key]] = data("COPYING")
                result["notices/libx264/AUTHORS"] = data("AUTHORS")
                result["notices/libx264/terms.txt"] = data("x264.h").split(b"*/", 1)[0] + b"*/\n"
            elif key == "zlib":
                result[NOTICES[key]] = data("LICENSE")
            elif key == "ffnvcodec":
                headers = []
                for name in sorted(members):
                    if name.startswith("include/ffnvcodec/") and name.endswith(".h"):
                        comment = data(name).split(b"*/", 1)[0]
                        if b"Permission is hereby granted" not in comment:
                            raise ValueError("Review the new terms of " + name)
                        headers.append(name.encode() + b"\n" + comment + b"*/\n")
                if not headers:
                    raise ValueError("Missing NVIDIA header notices")
                result[NOTICES[key]] = b"\n".join(headers)
            else:
                raise ValueError("Review the license for " + key)
    return result


def assemble(folder, destination):
    """Package only the checked inputs, two tools and their supporting records."""
    destination.mkdir(parents=True, exist_ok=True)
    metadata = RECIPE["inputs"]
    output = folder / "out"
    docs = notices(folder)
    for name in ("gcc-12-base", "gcc-mingw-w64-x86-64-win32-runtime", "mingw-w64-x86-64-dev"):
        path = f"notices/{name}.txt"
        docs[path] = (output / path).read_bytes()
    docs["notices/GeoSorter-LICENSE.txt"] = canonical(
        HERE.parent / "notices/GeoSorter-LICENSE.txt" if EXTRACTED else HERE.parents[1] / "LICENSE"
    )
    guide = canonical((HERE.parent if EXTRACTED else HERE) / "README.md")
    runtime = {**docs, "LICENSE": docs[NOTICES["ffmpeg"]], "README.txt": guide}
    for name in ("ffmpeg", "ffprobe"):
        runtime[f"bin/{name}.exe"] = (output / "bin" / f"{name}.exe").read_bytes()
    binaries = destination / (PREFIX + "-windows-x64.zip")
    binary_sha = write_zip(binaries, {"ffmpeg/" + key: value for key, value in runtime.items()})

    content = {**docs, "README.md": guide}
    for path in ("sources", "build-scripts", "out/config"):
        for item in (folder / path).iterdir():
            content[item.parent.name + "/" + item.name] = item.read_bytes()
    inventory = {
        "version": RECIPE["version"],
        "license": "GPL-3.0-or-later",
        "binary_archive_sha256": binary_sha,
        "binary_files": table(runtime),
        "source_files": table(content),
        "inputs": metadata,
        "linked_libraries": {
            k: {
                "source": "sources/" + item["file"],
                "notice": NOTICES[k],
                "role": "headers" if k == "ffnvcodec" else "static",
            }
            for k, item in metadata.items() if k != "ffmpeg"
        },
        "patches": [],
    }
    content["inventory.json"] = (json.dumps(inventory, indent=2, sort_keys=True) + "\n").encode()
    source = destination / (PREFIX + "-source.zip")
    source_sha = write_zip(source, content)
    sums = f"{binary_sha}  {binaries.name}\n{source_sha}  {source.name}\n"
    (destination / "SHA256SUMS.txt").write_text(sums, encoding="ascii", newline="\n")
    print(sums, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT)
    parser.add_argument("--image", help="Use an existing local Docker toolchain without pulling")
    parser.add_argument("--jobs", type=int, default=min(os.cpu_count() or 4, 8))
    args = parser.parse_args()
    if os.name != "posix" or args.jobs < 1:
        parser.error("Use Linux with Docker and a positive job count")
    if args.output.exists() and any(args.output.iterdir()):
        parser.error("Use an empty output directory to keep prior builds intact")
    with tempfile.TemporaryDirectory(prefix="geosorter-ffmpeg-") as scratch:
        stage = Path(scratch)
        build(stage, args.image, args.jobs)
        assemble(stage, args.output)


if __name__ == "__main__":
    main()
