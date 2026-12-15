"""Repackage a tested candidate in the protected Windows signing job.

The signing runner never imports the application or runs any unpacked program.
Only the encrypted candidate leaves this job.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import shutil
import subprocess
import tomllib
import zipfile

from build_release import BUILD, ROOT, compile_installer
from release_evidence import check_candidate, digest, write_template

UNSIGNED = BUILD / "unsigned"
RELEASE = ROOT / "output/releases"
SIGNER = ROOT / "packaging/Sign-Windows.ps1"


def unpack(archive, destination):
    """Keep every member inside one fresh GeoSorter folder on Windows."""
    destination.mkdir(parents=True)
    with zipfile.ZipFile(archive) as bundle:
        for item in bundle.infolist():
            parts = item.filename.removesuffix("/").split("/")
            if parts[0] != "GeoSorter" or any(
                part in ("", ".", "..") or "\\" in part or ":" in part
                or part.endswith((" ", ".")) or ntpath.isreserved(part)
                for part in parts
            ):
                raise ValueError("Invalid application ZIP path")
            if not item.is_dir():
                target = destination.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(item) as source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
    return destination / "GeoSorter"


def sign(target, version):
    subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SIGNER),
                    "-Target", target, "-Version", version], cwd=ROOT, check=True)


def repackage(commit):
    record = check_candidate(UNSIGNED, commit=commit)
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    manifest = json.loads((UNSIGNED / "release-manifest.json").read_bytes())
    if version != record["version"] or "authenticode" in manifest:
        raise ValueError("Expected an unsigned candidate for this project version")
    stem = f"GeoSorter-{version}-windows-x64"
    RELEASE.mkdir(parents=True)
    bundle = unpack(UNSIGNED / f"{stem}.zip", BUILD / "signing")
    for filename in record["candidate_sha256"]:
        if filename not in (f"{stem}.zip", f"{stem}-Setup.exe", "release-manifest.json"):
            shutil.copy2(UNSIGNED / filename, RELEASE)

    sign("Application", version)
    manifest["authenticode"] = {
        "publisher_sha256": hashlib.sha256(os.environ["WINDOWS_SIGNING_CERT_SUBJECT"].encode()).hexdigest(),
        "app_sha256": digest(bundle / "GeoSorter.exe"),
    }
    (bundle / "release-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    shutil.copy2(bundle / "release-manifest.json", RELEASE)
    shutil.make_archive(str(RELEASE / stem), "zip", bundle.parent, bundle.name)
    compile_installer(bundle, version, BUILD / "inno/ISCC.exe")
    sign("Installer", version)
    write_template(RELEASE)
    check_candidate(RELEASE, commit=commit)


def main():
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if commit != os.environ["GITHUB_SHA"] or subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise ValueError("Signing requires the clean workflow commit")
    repackage(commit)


if __name__ == "__main__":
    main()
