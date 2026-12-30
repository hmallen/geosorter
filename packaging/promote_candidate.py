"""Stage verified Windows and optional Linux files and verify the same draft on a tag.

Only the explicit local 'stage' command can create a draft. Neither the tag
workflow nor this tool can publish one, replace assets or push a tag.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile

from release_evidence import CHECKS, ROOT, TEMPLATE, check_candidate, check_distribution, digest

REPO = "hmallen/geosorter"
SUMS = "SHA256SUMS.txt"
MARKER = "<!-- geosorter-acceptance-v1 "
HEX = re.compile("[0-9a-f]{64}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def release_target(tag, *, tagged):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    require(re.fullmatch(r"v\d+\.\d+\.\d+", tag) and tag == f"v{version}", "Wrong release tag")
    pin = json.loads((ROOT / ".github/windows-candidates" / f"{tag}.json").read_bytes())
    build = pin["build_commit"]
    require(re.fullmatch("[0-9a-f]{40}", build) and HEX.fullmatch(pin["checksums_sha256"]),
            "Invalid signed candidate pin")
    target = git("rev-parse", "HEAD")
    if tagged:
        require(git("rev-parse", f"refs/tags/{tag}^{{commit}}") == target, "Tag moved from the checkout")
    require(git("merge-base", build, target) == build, "The signed build must be an ancestor of the tag")

    # The tag must contain the new workflow, so its SHA differs from the build
    # embedded in the signed app. Allow only reviewed differences in build inputs.
    changed = set(git("diff", "--no-renames", "--name-only", build, target, "--",
                      "src", "frontend", "pyproject.toml", "uv.lock", "LICENSE", "packaging").splitlines())
    changed -= {"packaging/promote_candidate.py", "packaging/Test-PromotionSignatures.ps1",
                "packaging/RELEASE_NOTES.md"}
    lock = "frontend/package-lock.json"
    if lock in changed and git("rev-parse", f"{target}:{lock}") == pin.get("reviewed_lock_blob"):
        changed.remove(lock)
    require(not changed, f"Unreviewed changes since signing: {sorted(changed)}")
    return target, pin


def verify_signatures(directory, version, publisher):
    stem = f"GeoSorter-{version}-windows-x64"
    with tempfile.TemporaryDirectory(prefix="geosorter-signature-") as tmp:
        app = Path(tmp) / "GeoSorter.exe"
        with zipfile.ZipFile(directory / f"{stem}.zip") as archive:
            with archive.open("GeoSorter/GeoSorter.exe") as src, app.open("xb") as dest:
                shutil.copyfileobj(src, dest)
        subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File",
                        str(ROOT / "packaging/Test-PromotionSignatures.ps1"),
                        "-Installer", str(directory / f"{stem}-Setup.exe"),
                        "-Application", str(app), "-PublisherHash", publisher,
                        "-Version", version], check=True)


def check_directory(directory):
    files = list(directory.iterdir())
    require(len(files) == 8 and all(p.is_file() and not p.is_symlink() for p in files),
            "Expected exactly eight regular release files")


def verify_assets(directory, tag, pin):
    check_directory(directory)
    require(digest(directory / SUMS) == pin["checksums_sha256"], "Wrong signed checksum file")
    record = check_candidate(directory, commit=pin["build_commit"])
    require(tag == "v" + record["version"], "Candidate version differs from tag")
    manifest = json.loads((directory / "release-manifest.json").read_bytes())
    require("authenticode" in manifest, "Unsigned candidate")
    verify_signatures(directory, record["version"], manifest["authenticode"]["publisher_sha256"])
    return sorted([*record["candidate_sha256"], TEMPLATE, SUMS])


def linux_assets(tag, pin):
    """Derive both allowed Linux downloads from one reviewed archive digest."""
    if "linux_sha256" not in pin:
        return {}
    sha = pin["linux_sha256"]
    require(HEX.fullmatch(sha), "Invalid Linux archive pin")
    name = f"GeoSorter-{tag[1:]}-linux-x64.tar.gz"
    checksum = f"{sha}  {name}\n".encode("ascii")
    return {name: sha, name + ".sha256": hashlib.sha256(checksum).hexdigest()}


def verify_linux(folder, tag, pin):
    expected = linux_assets(tag, pin)
    if not expected:
        require(folder is None or not folder.exists(), "Unexpected Linux assets")
        return
    require(folder is not None and folder.is_dir(), "Provide the pinned Linux release directory")
    for name, sha in expected.items():
        file = folder / name
        require(file.is_file() and not file.is_symlink() and digest(file) == sha,
                f"Wrong Linux release file: {name}")
    with tarfile.open(folder / next(iter(expected)), "r:gz") as archive:
        info = archive.getmember("GeoSorter/release-manifest.json")
        require(info.isfile() and info.size < 1_000_000, "Invalid Linux release manifest")
        manifest = json.load(archive.extractfile(info))
    require(manifest["platform"] == "linux-x64" and manifest["version"] == tag[1:] and
            manifest["git_commit"] == pin["build_commit"], "Linux and Windows builds differ")


# One public prerelease was authorized without clean Windows 11 snapshots.
# Both archive pins and the build revision identify the exact reviewed files.
PREVIEW_024 = (
    "v0.2.4",
    "691dce5d52fae58aaa9316ccb444944432da3eb0",
    "b6a2e89d8f4ffad01540d494acf6fcd12f0a4762dba8be2af7e08483ac46e672",
    "f1232e9ff3cd52b55cb4ab21a3e15cfd5ad98514ed14f3a39a247b6d0778a347",
)
UNTESTED_024 = frozenset({
    "clean_windows_11_installer", "clean_windows_11_zip", "existing_install_upgrade",
    "installer_while_running", "uninstall_reinstall", "native_dialogs_and_tray",
    "h264_hevc_seek_fullscreen_offline",
})
DISCLOSURE = "**Untested on clean Windows 11 systems**"


def untested_checks(tag, pin):
    key = (tag, pin["build_commit"], pin["checksums_sha256"], pin.get("linux_sha256"))
    return UNTESTED_024 if key == PREVIEW_024 else frozenset()


def check_review(directory, evidence, tag, pin):
    untested = untested_checks(tag, pin)
    if not untested:
        return check_distribution(directory, evidence, commit=pin["build_commit"])

    expected = check_candidate(directory, commit=pin["build_commit"])
    actual = json.loads(evidence.read_bytes())
    checks = actual.pop("checks")
    expected.pop("checks")
    require(actual == expected and set(checks) == set(CHECKS), "Review differs from the signed build")
    for name, row in checks.items():
        status = "UNTESTED" if name in untested else "PASS"
        require(row["status"] == status and row["evidence"].strip() and
                (name in untested or row["reviewer"].strip()), f"Missing prerelease evidence for {name}")


def receipt(record, tag, target, pin):
    # Retain reviewer identities and evidence locally. Only per-row digests
    # and decisions travel with the draft. Never upload the private record.
    checks = {}
    for name in CHECKS:
        row = record["checks"][name]
        checks[name] = {"status": row["status"],
                        "sha256": hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()}
    return {"tag": tag, "target": target, "build": pin["build_commit"],
            "checksums": pin["checksums_sha256"], "checks": checks}


def validate_receipt(value, tag, target, pin):
    require(value["tag"] == tag and value["target"] == target and
            value["build"] == pin["build_commit"] and value["checksums"] == pin["checksums_sha256"],
            "Draft acceptance is for a different candidate or target")
    checks = value["checks"]
    require(set(checks) == set(CHECKS), "Incomplete acceptance receipt")
    untested = untested_checks(tag, pin)
    for name, row in checks.items():
        expected = "UNTESTED" if name in untested else "PASS"
        require(row["status"] == expected and HEX.fullmatch(row["sha256"]),
                f"Unaccepted check: {name}")


def api(path, *, pages=False, output=None):
    args = ["gh", "api", "--hostname", "github.com", "--method", "GET", f"repos/{REPO}/{path}"]
    if pages:
        args += ["--paginate", "--slurp"]
    if output is not None:
        with output.open("xb") as dest:
            subprocess.run([*args, "-H", "Accept: application/octet-stream"], stdout=dest, check=True)
        return
    result = json.loads(subprocess.check_output(args))
    return [item for page in result for item in page] if pages else result


def releases(tag):
    # The public by-tag endpoint omits unpublished drafts.
    return [r for r in api("releases?per_page=100", pages=True) if r["tag_name"] == tag]


def download(folder, tag, target, pin):
    matches = releases(tag)
    require(len(matches) == 1, "Expected exactly one previously staged draft")
    draft = matches[0]
    require(draft["draft"] is True and draft["prerelease"] is True and
            draft["target_commitish"] == target, "Expected an unpublished prerelease for this commit")
    if untested_checks(tag, pin):
        require(DISCLOSURE in draft["body"], "Missing clean Windows testing disclosure")
    markers = [line for line in draft["body"].splitlines() if line.startswith(MARKER)]
    require(len(markers) == 1 and markers[0].endswith(" -->"), "Missing or ambiguous acceptance receipt")
    value = json.loads(markers[0][len(MARKER):-4])
    validate_receipt(value, tag, target, pin)

    # Resolve filenames only from the independently pinned checksum file.
    assets = {a["name"]: a for a in draft["assets"]}
    linux = linux_assets(tag, pin)
    require(len(assets) == len(draft["assets"]) == 8 + len(linux) and SUMS in assets
            and set(linux) <= set(assets), "Unexpected draft asset set")
    files = folder / "assets"
    files.mkdir(parents=True)

    def fetch(name, expected, dest=files):
        asset = assets[name]
        require(asset["state"] == "uploaded" and asset["digest"] == "sha256:" + expected
                and type(asset["id"]) is int, f"Wrong remote asset: {name}")
        api(f"releases/assets/{asset['id']}", output=dest / name)
        require(digest(dest / name) == expected, f"Downloaded bytes differ: {name}")

    fetch(SUMS, pin["checksums_sha256"])
    for line in (files / SUMS).read_text(encoding="ascii").splitlines():
        sha, name = line.split("  ", 1)
        require(HEX.fullmatch(sha) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)
                and name in assets, "Invalid or missing draft asset")
        fetch(name, sha)
    if linux:
        (folder / "linux").mkdir()
        for name, expected in linux.items():
            fetch(name, expected, folder / "linux")
    (folder / "receipt.json").write_text(json.dumps(value), encoding="utf-8")


def verify_download(folder, tag, target, pin, *, evidence=None):
    value = json.loads((folder / "receipt.json").read_bytes())
    validate_receipt(value, tag, target, pin)
    directory = folder / "assets"
    verify_assets(directory, tag, pin)
    verify_linux(folder / "linux", tag, pin)
    if evidence is not None:
        check_review(directory, evidence, tag, pin)
        require(value == receipt(json.loads(evidence.read_bytes()), tag, target, pin),
                "Staged receipt differs from local acceptance")


def stage(directory, evidence, tag, target, pin, *, linux_dir=None):
    require(not os.environ.get("GITHUB_ACTIONS"), "Draft staging is local only")
    require(not git("status", "--porcelain", "--untracked-files=normal", "--", ".github", "packaging",
                    "src", "frontend", "pyproject.toml", "uv.lock", "LICENSE"), "Use a clean release checkout")
    check_directory(directory)
    with tempfile.TemporaryDirectory(prefix="geosorter-stage-") as temp:
        # Upload only a private snapshot of the bytes checked below.
        snapshot = Path(temp) / "candidate"
        shutil.copytree(directory, snapshot, symlinks=True)
        names = verify_assets(snapshot, tag, pin)
        uploads = [snapshot / name for name in names]
        linux = linux_assets(tag, pin)
        if linux:
            require(linux_dir is not None, "Provide --linux-dir for this release")
            bundle = Path(temp) / "linux"
            bundle.mkdir()
            for name in linux:
                shutil.copy2(linux_dir / name, bundle / name, follow_symlinks=False)
                uploads.append(bundle / name)
            verify_linux(bundle, tag, pin)
        else:
            require(linux_dir is None, "Unexpected Linux assets")
        local = Path(temp) / "acceptance.json"
        shutil.copyfile(evidence, local)
        check_review(snapshot, local, tag, pin)
        approval = receipt(json.loads(local.read_bytes()), tag, target, pin)
        validate_receipt(approval, tag, target, pin)
        require(not releases(tag), "An existing release or draft will not be replaced")
        refs = api(f"git/matching-refs/tags/{tag}")
        require(not any(r["ref"] == f"refs/tags/{tag}" for r in refs), "Stage before pushing the tag")
        notes = (ROOT / "packaging/RELEASE_NOTES.md").read_text(encoding="utf-8").rstrip()
        if untested_checks(tag, pin):
            require(DISCLOSURE in notes, "Missing clean Windows testing disclosure")
        notes += "\n\n" + MARKER + json.dumps(approval, sort_keys=True) + " -->\n"
        title = f"GeoSorter {tag} Windows preview" if not linux else f"GeoSorter {tag} for Windows and Linux"
        subprocess.run(["gh", "release", "create", tag, "--repo", f"github.com/{REPO}",
                        "--target", target, "--draft", "--prerelease", "--title",
                        title, "--notes-file", "-", *map(str, uploads)], input=notes.encode(), check=True)
        downloaded = Path(temp) / "downloaded"
        download(downloaded, tag, target, pin)
        verify_download(downloaded, tag, target, pin, evidence=local)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "stage", "download", "verify-tag"])
    parser.add_argument("tag")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--linux-dir", type=Path, help="Folder with the pinned .tar.gz and .sha256")
    args = parser.parse_args()
    if args.linux_dir and args.action not in ("check", "stage"):
        parser.error("Use --linux-dir with check or stage")
    if args.action == "download" and args.evidence:
        parser.error("Use --evidence with verify-tag after downloading")
    try:
        target, pin = release_target(args.tag, tagged=args.action in ("download", "verify-tag"))
        if args.action == "stage":
            if not args.evidence:
                parser.error("Staging requires --evidence")
            stage(args.directory, args.evidence, args.tag, target, pin, linux_dir=args.linux_dir)
            print("Unpublished draft staged and verified. No tag pushed.")
        elif args.action == "check":
            verify_assets(args.directory, args.tag, pin)
            if args.linux_dir:
                verify_linux(args.linux_dir, args.tag, pin)
            print("Signed candidate verified. No files uploaded.")
            if args.evidence:
                check_review(args.directory, args.evidence, args.tag, pin)
                print("Acceptance record verified.")
        elif args.action == "download":
            download(args.directory, args.tag, target, pin)
        else:
            verify_download(args.directory, args.tag, target, pin, evidence=args.evidence)
            print("Tag matches the accepted, signed draft. No release changed or published.")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile, tarfile.TarError,
            subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Promotion stopped: {exc}\n")


if __name__ == "__main__":
    main()
