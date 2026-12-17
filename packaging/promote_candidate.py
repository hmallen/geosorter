"""Stage accepted Windows files from a local checkout and verify the same draft on a tag.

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


def receipt(record, tag, target, pin):
    # Retain reviewer identities and evidence locally. Only per-row digests
    # and decisions travel with the draft, never a ninth release asset.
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
    for name, row in checks.items():
        require(row["status"] == "PASS" and HEX.fullmatch(row["sha256"]),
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
    markers = [line for line in draft["body"].splitlines() if line.startswith(MARKER)]
    require(len(markers) == 1 and markers[0].endswith(" -->"), "Missing or ambiguous acceptance receipt")
    value = json.loads(markers[0][len(MARKER):-4])
    validate_receipt(value, tag, target, pin)

    # Resolve filenames only from the independently pinned checksum file.
    assets = {a["name"]: a for a in draft["assets"]}
    require(len(assets) == len(draft["assets"]) == 8 and SUMS in assets, "Unexpected draft asset set")
    files = folder / "assets"
    files.mkdir(parents=True)

    def fetch(name, expected):
        asset = assets[name]
        require(asset["state"] == "uploaded" and asset["digest"] == "sha256:" + expected
                and type(asset["id"]) is int, f"Wrong remote asset: {name}")
        api(f"releases/assets/{asset['id']}", output=files / name)
        require(digest(files / name) == expected, f"Downloaded bytes differ: {name}")

    fetch(SUMS, pin["checksums_sha256"])
    for line in (files / SUMS).read_text(encoding="ascii").splitlines():
        sha, name = line.split("  ", 1)
        require(HEX.fullmatch(sha) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)
                and name in assets, "Invalid or missing draft asset")
        fetch(name, sha)
    (folder / "receipt.json").write_text(json.dumps(value), encoding="utf-8")


def verify_download(folder, tag, target, pin, *, evidence=None):
    value = json.loads((folder / "receipt.json").read_bytes())
    validate_receipt(value, tag, target, pin)
    directory = folder / "assets"
    verify_assets(directory, tag, pin)
    if evidence is not None:
        check_distribution(directory, evidence, commit=pin["build_commit"])
        require(value == receipt(json.loads(evidence.read_bytes()), tag, target, pin),
                "Staged receipt differs from local acceptance")


def stage(directory, evidence, tag, target, pin):
    require(not os.environ.get("GITHUB_ACTIONS"), "Draft staging is local only")
    require(not git("status", "--porcelain", "--untracked-files=normal", "--", ".github", "packaging",
                    "src", "frontend", "pyproject.toml", "uv.lock", "LICENSE"), "Use a clean release checkout")
    check_directory(directory)
    with tempfile.TemporaryDirectory(prefix="geosorter-stage-") as temp:
        # Upload only a private snapshot of the bytes checked below.
        snapshot = Path(temp) / "candidate"
        shutil.copytree(directory, snapshot, symlinks=True)
        names = verify_assets(snapshot, tag, pin)
        local = Path(temp) / "acceptance.json"
        shutil.copyfile(evidence, local)
        check_distribution(snapshot, local, commit=pin["build_commit"])
        approval = receipt(json.loads(local.read_bytes()), tag, target, pin)
        validate_receipt(approval, tag, target, pin)
        require(not releases(tag), "An existing release or draft will not be replaced")
        refs = api(f"git/matching-refs/tags/{tag}")
        require(not any(r["ref"] == f"refs/tags/{tag}" for r in refs), "Stage before pushing the tag")
        notes = (ROOT / "packaging/RELEASE_NOTES.md").read_text(encoding="utf-8").rstrip()
        notes += "\n\n" + MARKER + json.dumps(approval, sort_keys=True) + " -->\n"
        subprocess.run(["gh", "release", "create", tag, "--repo", f"github.com/{REPO}",
                        "--target", target, "--draft", "--prerelease", "--title",
                        f"GeoSorter {tag} Windows preview", "--notes-file", "-",
                        *[str(snapshot / name) for name in names]], input=notes.encode(), check=True)
        downloaded = Path(temp) / "downloaded"
        download(downloaded, tag, target, pin)
        verify_download(downloaded, tag, target, pin, evidence=local)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "stage", "download", "verify-tag"])
    parser.add_argument("tag")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    if args.action == "download" and args.evidence:
        parser.error("Use --evidence with verify-tag after downloading")
    try:
        target, pin = release_target(args.tag, tagged=args.action in ("download", "verify-tag"))
        if args.action == "stage":
            if not args.evidence:
                parser.error("Staging requires --evidence")
            stage(args.directory, args.evidence, args.tag, target, pin)
            print("Unpublished draft staged and verified. No tag pushed.")
        elif args.action == "check":
            verify_assets(args.directory, args.tag, pin)
            print("Signed candidate verified. No files uploaded.")
            if args.evidence:
                check_distribution(args.directory, args.evidence, commit=pin["build_commit"])
                print("Acceptance record verified.")
        elif args.action == "download":
            download(args.directory, args.tag, target, pin)
        else:
            verify_download(args.directory, args.tag, target, pin, evidence=args.evidence)
            print("Tag matches the accepted, signed draft. No release changed or published.")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, zipfile.BadZipFile,
            subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Promotion stopped: {exc}\n")


if __name__ == "__main__":
    main()
