"""Build the native Linux x86-64 CLI and web interface in a portable tarball."""

import json
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
from pathlib import Path

from build_release import ROOT, digest, licenses

BUILD = ROOT / "output/release-build/linux"
RELEASE = ROOT / "output/linux-releases"


def archive_member(member):
    # Do not ship the build user's name or ownership in a portable archive.
    return member.replace(uid=0, gid=0, uname="root", gname="root", deep=False)


def main():
    if sys.platform != "linux" or platform.machine() != "x86_64" or platform.libc_ver()[0] != "glibc":
        raise SystemExit("Build on x86-64 Linux with glibc.")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ["GITHUB_REF_NAME"] != f"v{version}":
        raise SystemExit("Release tag must match the application version.")

    subprocess.run(["npm", "ci", "--ignore-scripts"], cwd=ROOT / "frontend", check=True)
    subprocess.run(["npm", "run", "build"], cwd=ROOT / "frontend", check=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
        "--distpath", BUILD / "dist", "--workpath", BUILD / "work",
        ROOT / "packaging/linux/geosorter.spec",
    ], cwd=ROOT, check=True)
    bundle = BUILD / "dist/geosorter"
    actual = subprocess.check_output([bundle / "geosorter", "version"], text=True, timeout=30)
    if actual.strip() != version:
        raise SystemExit("Packaged CLI version differs from pyproject.toml.")

    shutil.copy2(ROOT / "LICENSE", bundle)
    shutil.copyfile(ROOT / "packaging/linux/README.md", bundle / "README.md")
    manifest = {
        "version": version,
        "platform": "linux-x64",
        "git_commit": os.environ.get("GITHUB_SHA"),
        "python": platform.python_version(),
        "python_packages": licenses(bundle),
    }
    shutil.copy2(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", bundle / "third-party/python")
    (bundle / "release-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    RELEASE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=RELEASE) as staging:
        archive = Path(staging) / f"GeoSorter-{version}-linux-x64.tar.gz"
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            tar.add(bundle, arcname="GeoSorter", filter=archive_member)
        checksum = archive.with_name(archive.name + ".sha256")
        checksum.write_text(f"{digest(archive)}  {archive.name}\n", encoding="ascii")
        archive.replace(RELEASE / archive.name)
        checksum.replace(RELEASE / checksum.name)
    print(f"Linux release build: {RELEASE / archive.name}")


if __name__ == "__main__":
    main()
