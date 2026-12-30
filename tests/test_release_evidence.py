"""Offline fixtures for draft integrity and the subsequent distribution check."""

import hashlib
import io
import tarfile
import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "packaging" / "release_evidence.py"
spec = importlib.util.spec_from_file_location("release_evidence", SCRIPT)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def draft(tmp_path, monkeypatch):
    """Make a small self-contained source kit using the production packer."""
    import io
    import shutil
    import tarfile

    builder_spec = importlib.util.spec_from_file_location(
        "media_build", SCRIPT.parent / "ffmpeg/build.py"
    )
    builder = importlib.util.module_from_spec(builder_spec)
    builder_spec.loader.exec_module(builder)
    root = tmp_path / "draft"
    root.mkdir()
    checkout = tmp_path / "checkout"
    recipe = checkout / "packaging/ffmpeg"
    recipe.mkdir(parents=True)
    monkeypatch.setattr(release, "ROOT", checkout)
    monkeypatch.setattr(builder, "HERE", recipe)
    (recipe.parent / "GeoSorter.iss").write_bytes(b"test installer recipe")
    (checkout / "LICENSE").write_bytes(b"test project license")
    for name in (*builder.SCRIPTS, "README.md"):
        (recipe / name).write_bytes(name.encode())
    stage = tmp_path / "work"
    for name in ("sources", "build-scripts", "out/config", "out/notices", "out/bin"):
        (stage / name).mkdir(parents=True)
    names = {
        "ffmpeg": ["COPYING.GPLv2", "COPYING.GPLv3", "COPYING.LGPLv2.1",
                   "COPYING.LGPLv3", "CREDITS", "LICENSE.md"],
        "libx264": ["COPYING", "AUTHORS", "x264.h"],
        "zlib": ["LICENSE"],
        "ffnvcodec": ["include/ffnvcodec/test.h"],
    }
    for key, pin in builder.RECIPE["inputs"].items():
        archive = stage / "sources" / pin["file"]
        with tarfile.open(archive, "w:gz") as stream:
            for name in names[key]:
                data = b"/* Permission is hereby granted */" + name.encode()
                member = tarfile.TarInfo("upstream/" + name)
                member.size = len(data)
                stream.addfile(member, io.BytesIO(data))
        pin["sha256"] = release.digest(archive)
    (recipe / "sources.json").write_text(json.dumps(builder.RECIPE))
    for name, contents in builder.scripts().items():
        (stage / "build-scripts" / name).write_bytes(contents)
    flags = "--enable-gpl --enable-version3 --enable-libx264 --enable-zlib --enable-ffnvcodec"
    config = [f'#define FFMPEG_CONFIGURATION "{flags}"', "#define CONFIG_NONFREE 0"]
    config += [f"#define CONFIG_{key} 1" for key in ("GPLV3", "LIBX264", "ZLIB", "FFNVCODEC")]
    (stage / "out/config/config.h").write_text("\n".join(config))
    (stage / "out/config/toolchain.tsv").write_bytes(b"test toolchain")
    for name in ("gcc-12-base", "gcc-mingw-w64-x86-64-win32-runtime", "mingw-w64-x86-64-dev"):
        (stage / f"out/notices/{name}.txt").write_bytes(name.encode())
    tools = {tool: sha(tool.encode()) for tool in ("ffmpeg", "ffprobe")}
    for tool in tools:
        (stage / f"out/bin/{tool}.exe").write_bytes(tool.encode())
    media = tmp_path / "media"
    builder.assemble(stage, media)
    binary = media / (builder.PREFIX + "-windows-x64.zip")
    source = root / "ffmpeg-source.zip"
    shutil.copyfile(media / (builder.PREFIX + "-source.zip"), source)
    exif = root / "exiftool-source.tar.gz"
    exif.write_bytes(b"exiftool source")
    pins = [
        {"name": "ffmpeg", "sha256": release.digest(binary), "executables": tools,
         "version": builder.RECIPE["version"], "license": "GPL-3.0-or-later", "source": source.name},
        {"name": "ffmpeg-source", "file": source.name, "sha256": release.digest(source),
         "version": builder.RECIPE["version"], "revision": builder.RECIPE["inputs"]["ffmpeg"]["revision"]},
        {"name": "exiftool-source", "file": exif.name, "sha256": release.digest(exif)},
    ]
    manifest = {
        "version": "1.2.3",
        "git_commit": "a" * 40,
        "working_tree_dirty": False,
        "artifacts": pins,
        "smoke": [{"ok": True, "name": name} for name in release.SMOKE],
        "media_tool_sha256": tools,
    }
    contents = json.dumps(manifest)
    (root / "release-manifest.json").write_text(contents)
    (root / "ffmpeg-build-info.txt").write_text(f"configuration: {flags}\n" * 2)
    (root / "GeoSorter-1.2.3-windows-x64-Setup.exe").write_bytes(b"installer")
    with zipfile.ZipFile(root / "GeoSorter-1.2.3-windows-x64.zip", "w") as bundle:
        bundle.writestr("GeoSorter/release-manifest.json", contents)
        bundle.writestr("GeoSorter/GeoSorter.exe", b"test")
        with zipfile.ZipFile(binary) as runtime:
            for name in runtime.namelist():
                bundle.writestr("GeoSorter/_internal/tools/" + name, runtime.read(name))
    release.write_template(root, pins=pins)
    return root, pins


@pytest.fixture
def promotion(draft, monkeypatch):
    """Use the real release verifier and a tiny synthetic signed payload. Never contact GitHub."""
    import sys
    from types import SimpleNamespace

    directory, pins = draft
    monkeypatch.setitem(sys.modules, "release_evidence", release)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    spec = importlib.util.spec_from_file_location("promote_candidate", SCRIPT.parent / "promote_candidate.py")
    promote = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(promote)
    checkout = release.ROOT
    (checkout / "packaging/dependencies.json").write_text(json.dumps({"artifacts": pins}))
    (checkout / "packaging/RELEASE_NOTES.md").write_text("Source download instructions")
    (checkout / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    manifest = directory / "release-manifest.json"
    data = json.loads(manifest.read_bytes())
    data["authenticode"] = {"app_sha256": sha(b"test"), "publisher_sha256": sha(b"publisher")}
    manifest.write_text(json.dumps(data))
    app = directory / "GeoSorter-1.2.3-windows-x64.zip"
    with zipfile.ZipFile(app) as z:
        files = {name: z.read(name) for name in z.namelist()}
    files["GeoSorter/release-manifest.json"] = manifest.read_bytes()
    with zipfile.ZipFile(app, "w") as z:
        for name, payload in files.items():
            z.writestr(name, payload)
    release.write_template(directory)
    record = release.check_candidate(directory)
    for row in record["checks"].values():
        row.update(status="PASS", reviewer="private tester", evidence="private log")
    evidence = checkout / "completed.json"
    evidence.write_text(json.dumps(record))
    pin = {"build_commit": "a" * 40, "checksums_sha256": release.digest(directory / "SHA256SUMS.txt"),
           "reviewed_lock_blob": "f" * 40}
    folder = checkout / ".github/windows-candidates"
    folder.mkdir(parents=True)
    (folder / "v1.2.3.json").write_text(json.dumps(pin))
    target = "b" * 40
    args = ("v1.2.3", target, pin)
    calls, drafts, uploads = [], [], {}

    def run(cmd, *, check, input=None, stdout=None):
        assert check
        if cmd[0] == "pwsh":
            assert Path(cmd[cmd.index("-Application") + 1]).read_bytes() == b"test"
            assert Path(cmd[cmd.index("-Installer") + 1]).read_bytes() == b"installer"
            calls.append("verify signatures")
        elif cmd[:3] == ["gh", "release", "create"]:
            assert "--draft" in cmd and "--prerelease" in cmd and "--clobber" not in cmd
            assert cmd[cmd.index("--target") + 1] == target
            assert b"private" not in input and b"Source download instructions" in input
            assets = []
            files = cmd[cmd.index("--notes-file") + 2:]
            for key, path in enumerate(map(Path, files), 1):
                uploads[key] = path.read_bytes()
                assets.append({"name": path.name, "id": key, "state": "uploaded",
                               "digest": "sha256:" + sha(uploads[key])})
            drafts.append({"tag_name": cmd[3], "target_commitish": target, "body": input.decode(),
                           "draft": True, "prerelease": True, "assets": assets})
            calls.append("create draft")
        else:
            assert cmd[:2] == ["gh", "api"] and "GET" in cmd
            asset = next(part for part in cmd if "/releases/assets/" in part)
            stdout.write(uploads[int(asset.split("/")[-1])])

    def query(cmd):
        assert cmd[:2] == ["gh", "api"] and "GET" in cmd
        if any("/git/matching-refs/" in part for part in cmd):
            return b"[]"
        assert "--paginate" in cmd and "--slurp" in cmd
        return json.dumps([[], drafts]).encode()

    promote.git = lambda *args: ""
    promote.subprocess = SimpleNamespace(run=run, check_output=query)
    return SimpleNamespace(tool=promote, directory=directory, args=args, evidence=evidence,
                           calls=calls, drafts=drafts, uploads=uploads, output=checkout / "runner")


def test_stage_and_verify_tag_use_only_the_eight_signed_files(promotion):
    p = promotion
    p.tool.stage(p.directory, p.evidence, *p.args)
    p.tool.download(p.output, *p.args)
    p.tool.verify_download(p.output, *p.args)
    assert p.calls == ["verify signatures", "create draft", "verify signatures", "verify signatures"]
    assert {f.name: f.read_bytes() for f in (p.output / "assets").iterdir()} == {
        f.name: f.read_bytes() for f in p.directory.iterdir()
    }
    with pytest.raises(ValueError, match="not be replaced"):
        p.tool.stage(p.directory, p.evidence, *p.args)
    assert p.calls.count("create draft") == 1


def linux_pair(p, commit=None):
    tag, _, pin = p.args
    folder = p.output.parent / "native"
    folder.mkdir()
    archive = folder / f"GeoSorter-{tag[1:]}-linux-x64.tar.gz"
    item = tarfile.TarInfo("GeoSorter/release-manifest.json")
    contents = json.dumps({"git_commit": commit or pin["build_commit"],
                           "version": tag[1:], "platform": "linux-x64"}).encode()
    item.size = len(contents)
    with tarfile.open(archive, "w:gz") as tar:
        tar.addfile(item, io.BytesIO(contents))
    pin["linux_sha256"] = sha(archive.read_bytes())
    (folder / (archive.name + ".sha256")).write_bytes(
        f"{pin['linux_sha256']}  {archive.name}\n".encode("ascii"))
    return folder, archive


def test_combined_release_verifies_exact_linux_pair_and_preserves_windows_set(promotion):
    p = promotion
    folder, archive = linux_pair(p)
    (folder / "private.log").write_text("never upload")
    p.tool.stage(p.directory, p.evidence, *p.args, linux_dir=folder)
    assert len(p.drafts[0]["assets"]) == 10
    p.tool.download(p.output, *p.args)
    p.tool.verify_download(p.output, *p.args, evidence=p.evidence)
    assert len(list((p.output / "assets").iterdir())) == 8
    assert {f.name for f in (p.output / "linux").iterdir()} == {archive.name, archive.name + ".sha256"}
    (p.output / "linux" / archive.name).write_bytes(b"replacement")
    with pytest.raises(ValueError, match="Wrong Linux"):
        p.tool.verify_download(p.output, *p.args)
    p.drafts[0]["assets"].pop()
    with pytest.raises(ValueError, match="asset set"):
        p.tool.download(p.output.parent / "redownload", *p.args)


@pytest.mark.parametrize("problem", ["commit", "checksum", "archive", "directory"])
def test_linux_mismatch_blocks_combined_draft(promotion, problem):
    p = promotion
    folder, archive = linux_pair(p, "f" * 40 if problem == "commit" else None)
    if problem == "checksum":
        (folder / (archive.name + ".sha256")).write_bytes(b"wrong name")
    if problem == "archive":
        archive.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Linux|linux-dir"):
        p.tool.stage(p.directory, p.evidence, *p.args, linux_dir=None if problem == "directory" else folder)
    assert not p.drafts


def test_prerelease_exception_binds_each_pin_and_discloses_missing_tests(promotion, monkeypatch):
    p = promotion
    tag, _, pin = p.args
    folder, _ = linux_pair(p)
    assert not p.tool.untested_checks(tag, pin)
    monkeypatch.setattr(p.tool, "PREVIEW_024", (
        tag, pin["build_commit"], pin["checksums_sha256"], pin["linux_sha256"]))
    for key in ("build_commit", "checksums_sha256", "linux_sha256"):
        assert not p.tool.untested_checks(tag, {**pin, key: "0" * len(pin[key])})
    assert not p.tool.untested_checks("v1.2.4", pin)
    assert len(p.tool.untested_checks(tag, pin)) == 7
    review = json.loads(p.evidence.read_bytes())
    for name in p.tool.UNTESTED_024:
        review["checks"][name] = {"status": "UNTESTED", "reviewer": "", "evidence": "No clean VM"}
    p.evidence.write_text(json.dumps(review))
    with pytest.raises(ValueError, match="disclosure"):
        p.tool.stage(p.directory, p.evidence, *p.args, linux_dir=folder)
    assert not p.drafts
    with (p.tool.ROOT / "packaging/RELEASE_NOTES.md").open("a") as notes:
        notes.write("\n" + p.tool.DISCLOSURE)
    p.tool.stage(p.directory, p.evidence, *p.args, linux_dir=folder)
    draft = p.drafts[0]
    assert draft["prerelease"] and draft["body"].count("UNTESTED") == 7
    p.tool.download(p.output, *p.args)
    p.tool.verify_download(p.output, *p.args, evidence=p.evidence)
    body = draft["body"]
    for forged in (body.replace(p.tool.DISCLOSURE, ""), body.replace("UNTESTED", "PASS", 1),
                   body.replace("PASS", "UNTESTED", 1)):
        draft["body"] = forged
        with pytest.raises(ValueError):
            p.tool.download(p.output.parent / "forged", *p.args)
    with pytest.raises(ValueError, match="Missing acceptance"):
        release.check_distribution(p.directory, p.evidence, commit=pin["build_commit"])
    review["checks"]["corresponding_source_review"]["status"] = "UNTESTED"
    p.evidence.write_text(json.dumps(review))
    with pytest.raises(ValueError, match="corresponding_source_review"):
        p.tool.check_review(p.directory, p.evidence, tag, pin)


def test_promotion_refuses_pending_and_even_a_self_consistent_rebuild(promotion):
    p = promotion
    with pytest.raises(ValueError, match="Missing acceptance"):
        p.tool.stage(p.directory, p.directory / release.TEMPLATE, *p.args)
    (p.directory / "GeoSorter-1.2.3-windows-x64-Setup.exe").write_bytes(b"rebuilt")
    release.write_template(p.directory)
    with pytest.raises(ValueError, match="Wrong signed checksum"):
        p.tool.stage(p.directory, p.evidence, *p.args)
    assert not p.drafts


def test_local_recheck_compares_the_receipt_to_private_results(promotion):
    p = promotion
    p.tool.stage(p.directory, p.evidence, *p.args)
    p.tool.download(p.output, *p.args)
    p.tool.verify_download(p.output, *p.args, evidence=p.evidence)
    record = json.loads(p.evidence.read_bytes())
    record["checks"][release.CHECKS[0]]["evidence"] = "a different result"
    p.evidence.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="differs from local acceptance"):
        p.tool.verify_download(p.output, *p.args, evidence=p.evidence)


def test_stage_requires_committed_inputs_and_refuses_an_existing_tag(promotion, monkeypatch):
    p = promotion
    p.tool.git = lambda *args: "?? .github/workflows/windows-release.yml"
    with pytest.raises(ValueError, match="clean release checkout"):
        p.tool.stage(p.directory, p.evidence, *p.args)
    p.tool.git = lambda *args: ""
    monkeypatch.setattr(p.tool, "api", lambda path, **kw: [] if path.startswith("releases")
                        else [{"ref": "refs/tags/v1.2.3"}])
    with pytest.raises(ValueError, match="before pushing the tag"):
        p.tool.stage(p.directory, p.evidence, *p.args)
    assert not p.drafts


@pytest.mark.parametrize("change", ["absent", "published", "target", "receipt", "pending", "extra",
                                     "missing", "digest", "changed_download"])
def test_tag_refuses_incomplete_or_wrong_draft(promotion, change):
    p = promotion
    p.tool.stage(p.directory, p.evidence, *p.args)
    draft = p.drafts[0]
    if change == "absent":
        p.drafts.clear()
    elif change == "published":
        draft["draft"] = False
    elif change == "target":
        draft["target_commitish"] = "c" * 40
    elif change == "receipt":
        draft["body"] = "no acceptance"
    elif change == "pending":
        draft["body"] = draft["body"].replace("PASS", "PENDING", 1)
    elif change == "extra":
        draft["assets"].append(dict(draft["assets"][0], name="qa.zip"))
    elif change == "missing":
        draft["assets"].pop()
    elif change == "digest":
        draft["assets"][0]["digest"] = "sha256:" + "0" * 64
    else:
        p.uploads[1] = b"changed in transfer"
    with pytest.raises(ValueError):
        p.tool.download(p.output, *p.args)
    assert p.calls.count("create draft") == 1


def test_release_target_allows_reviewed_lock_but_no_app_drift(promotion):
    tool = promotion.tool
    tag, target, pin = promotion.args
    changes = ["frontend/package-lock.json"]
    results = {"HEAD": target, "refs/tags/v1.2.3^{commit}": target,
               f"{target}:frontend/package-lock.json": pin["reviewed_lock_blob"]}

    def git(command, *args):
        if command == "merge-base":
            return pin["build_commit"]
        if command == "diff":
            return "\n".join(changes)
        assert command == "rev-parse"
        return results[args[0]]

    tool.git = git
    assert tool.release_target(tag, tagged=True) == (target, pin)
    with pytest.raises(ValueError, match="Wrong release tag"):
        tool.release_target("v1.2.4", tagged=True)
    results["refs/tags/v1.2.3^{commit}"] = "c" * 40
    with pytest.raises(ValueError, match="Tag moved"):
        tool.release_target(tag, tagged=True)
    results["refs/tags/v1.2.3^{commit}"] = target
    changes.append("src/geosorter/desktop.py")
    with pytest.raises(ValueError, match="Unreviewed"):
        tool.release_target(tag, tagged=True)
    changes.pop()
    results[f"{target}:frontend/package-lock.json"] = "e" * 40
    with pytest.raises(ValueError, match="Unreviewed"):
        tool.release_target(tag, tagged=True)


def test_only_the_windows_verifier_handles_windows_tags():
    workflows = SCRIPT.parents[1] / ".github/workflows"
    preview = (workflows / "windows-preview.yml").read_text()
    tagged = (workflows / "windows-release.yml").read_text()
    assert "tags:" not in preview and "gh release create" not in preview
    assert "  push:\n    branches: [main]" in preview
    assert "github.event_name != 'push'" in preview
    assert "github.ref == 'refs/heads/main' && github.ref_protected" in preview
    assert "environment: windows-signing" in preview and preview.count("id-token: write") == 1
    assert "path: output/releases/" not in preview and "path: output/desktop-qa/" not in preview
    assert "GeoSorter-qa.cms" in preview and "unsigned.aes" in preview
    assert "tags: ['v*']" in tagged and "promote_candidate.py verify-tag" in tagged
    assert "promote_candidate.py download" in tagged
    for forbidden in ("build_release.py", "sign_candidate.py", "gh release", "upload-artifact", "id-token:", " stage "):
        assert forbidden not in tagged


def test_draft_alone_never_passes_distribution(draft):
    root, pins = draft
    release.check_candidate(root, commit="a" * 40, pins=pins)
    with pytest.raises(ValueError, match="commit"):
        release.check_candidate(root, commit="b" * 40, pins=pins)
    with pytest.raises(ValueError, match="evidence"):
        release.check_distribution(root, None, None, pins=pins)
    with pytest.raises(ValueError, match="Missing acceptance"):
        release.check_distribution(root, root / release.TEMPLATE, root / "absent.zip", pins=pins)


@pytest.fixture
def signing(draft, monkeypatch):
    import sys

    root, pins = draft
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    monkeypatch.setitem(sys.modules, "release_evidence", release)
    spec = importlib.util.spec_from_file_location("sign_candidate", SCRIPT.parent / "sign_candidate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (root.parent / "pyproject.toml").write_text('[project]\nversion = "1.2.3"')
    module.ROOT = root.parent
    module.BUILD = root.parent / "build"
    module.RELEASE = root.parent / "signed"
    module.UNSIGNED = root
    module.check_candidate = lambda path, commit: release.check_candidate(path, pins=pins, commit=commit)
    module.write_template = lambda path: release.write_template(path, pins=pins)
    monkeypatch.setenv("WINDOWS_SIGNING_CERT_SUBJECT", "test publisher")
    return module


def test_sign_only_the_verified_app_then_its_rebuilt_installer(signing):
    calls = []
    setup = signing.RELEASE / "GeoSorter-1.2.3-windows-x64-Setup.exe"

    def sign(target, version):
        assert version == "1.2.3"
        calls.append(target)
        if target == "Application":
            (signing.BUILD / "signing/GeoSorter/GeoSorter.exe").write_bytes(b"signed app")
        else:
            assert setup.read_bytes() == b"rebuilt"
            setup.write_bytes(b"signed installer")

    def compile_installer(bundle, version, iscc):
        assert (bundle / "GeoSorter.exe").read_bytes() == b"signed app"
        assert (bundle / "release-manifest.json").read_bytes() == (signing.RELEASE / "release-manifest.json").read_bytes()
        setup.write_bytes(b"rebuilt")
        calls.append("rebuild")

    signing.sign = sign
    signing.compile_installer = compile_installer
    with pytest.raises(ValueError, match="commit"):
        signing.repackage("b" * 40)
    signing.repackage("a" * 40)
    assert calls == ["Application", "rebuild", "Installer"]
    record = signing.check_candidate(signing.RELEASE, commit="a" * 40)
    assert record["candidate_sha256"][setup.name] == sha(b"signed installer")
    assert all(check["status"] == "PENDING" for check in record["checks"].values())
    with zipfile.ZipFile(signing.RELEASE / "GeoSorter-1.2.3-windows-x64.zip") as app:
        assert app.read("GeoSorter/GeoSorter.exe") == b"signed app"
        assert json.loads(app.read("GeoSorter/release-manifest.json"))["authenticode"] == {
            "publisher_sha256": sha(b"test publisher"), "app_sha256": sha(b"signed app"),
        }
    with pytest.raises(ValueError, match="unsigned"):
        signing.UNSIGNED = signing.RELEASE
        signing.repackage("a" * 40)


@pytest.mark.parametrize("entry", ["other/tool.exe", "GeoSorter/../bad", "GeoSorter/file:stream",
                                   "GeoSorter/CON", r"GeoSorter/sub\..\bad", "GeoSorter/dir. /bad"])
def test_signing_rejects_ambiguous_archive_paths(signing, entry):
    archive = signing.ROOT / "ambiguous.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(entry, b"data")
    with pytest.raises(ValueError, match="ZIP path"):
        signing.unpack(archive, signing.BUILD)


@pytest.mark.parametrize(
    "asset",
    [
        "GeoSorter-1.2.3-windows-x64-Setup.exe",
        "ffmpeg-source.zip",
        "exiftool-source.tar.gz",
        "ffmpeg-build-info.txt",
        "SHA256SUMS.txt",
        "stale.exe",
    ],
)
def test_changed_or_extra_release_files_fail_integrity(draft, asset):
    root, pins = draft
    (root / asset).write_bytes(b"unreviewed")
    with pytest.raises(ValueError):
        release.check_candidate(root, pins=pins)


def test_checked_evidence_is_bound_to_binaries_and_materials(draft):
    root, pins = draft
    record = release.check_candidate(root, pins=pins)
    evidence = root.parent / "test-evidence.json"
    materials = root / "ffmpeg-source.zip"
    for check in record["checks"].values():
        check.update(status="PASS", reviewer="unit test", evidence="test fixture only")
    evidence.write_text(json.dumps(record))
    release.check_distribution(root, evidence, pins=pins)
    release.check_distribution(root, evidence, materials, pins=pins)
    wrong = root.parent / "unrelated.zip"
    wrong.write_bytes(b"replaced")
    with pytest.raises(ValueError, match="checksum differs"):
        release.check_distribution(root, evidence, wrong, pins=pins)
    record["ffmpeg_build_materials"]["archive_sha256"] = "0" * 64
    evidence.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="different build"):
        release.check_distribution(root, evidence, pins=pins)
    record["candidate_sha256"]["GeoSorter-1.2.3-windows-x64-Setup.exe"] = "0" * 64
    evidence.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="different build"):
        release.check_distribution(root, evidence, pins=pins)


@pytest.mark.parametrize(
    "gap", ["headers", "zlib", "source", "notice", "patch", "inventory", "revision", "recipe"]
)
def test_incomplete_materials_cannot_be_approved(draft, gap):
    root, pins = draft
    expected = release.check_candidate(root, pins=pins)
    assert expected["ffmpeg_build_materials"]["configured_libraries"] == [
        "ffnvcodec", "libx264", "zlib"
    ]
    path = root / "ffmpeg-source.zip"
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    inventory = json.loads(files.pop("inventory.json"))
    libs = inventory["linked_libraries"]
    if gap == "headers":
        del libs["ffnvcodec"]
    elif gap == "zlib":
        del libs["zlib"]
    elif gap == "source":
        files[libs["libx264"]["source"]] = b"unrelated library"
    elif gap == "patch":
        inventory["patches"] = ["patches/missing"]
    elif gap == "notice":
        del files[libs["zlib"]["notice"]]
    elif gap == "inventory":
        inventory["binary_files"]["bin/ffmpeg.exe"] = "0" * 64
    elif gap == "revision":
        inventory["inputs"]["ffmpeg"]["revision"] = "0" * 40
    elif gap == "recipe":
        files["build-scripts/build.sh"] = b"unrelated code"
    # Recompute internal and outer hashes to exercise semantic checks as well.
    inventory["source_files"] = {name: sha(data) for name, data in files.items()}
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("inventory.json", json.dumps(inventory))
    pins[1]["sha256"] = release.digest(path)
    info = (root / "ffmpeg-build-info.txt").read_text()
    with pytest.raises(ValueError):
        release._check_ffmpeg(root, {p["name"]: p for p in pins}, info)


@pytest.mark.parametrize("change", ["ffplay", "ffprobe", "missing-license"])
def test_repackaging_unreviewed_runtime_is_refused(draft, change):
    root, pins = draft
    path = root / "GeoSorter-1.2.3-windows-x64.zip"
    with zipfile.ZipFile(path) as bundle:
        files = {n: bundle.read(n) for n in bundle.namelist()}
    base = "GeoSorter/_internal/tools/ffmpeg/"
    if change == "missing-license":
        del files[base + "LICENSE"]
    else:
        files[base + "bin/" + change + ".exe"] = b"unreviewed"
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    with pytest.raises(ValueError, match="Packaged FFmpeg"):
        release.write_template(root, pins=pins)


@pytest.fixture
def kit_builder(draft, monkeypatch):
    """Exercise the real kit packaging without running a media binary or Setup."""
    import sys

    root, pins = draft
    monkeypatch.setitem(sys.modules, "release_evidence", release)
    kit_spec = importlib.util.spec_from_file_location(
        "windows_kit", SCRIPT.with_name("make_windows_test_kit.py")
    )
    kit = importlib.util.module_from_spec(kit_spec)
    kit_spec.loader.exec_module(kit)
    kit.GUIDE = SCRIPT.parent / "windows-test-kit"
    ffmpeg = kit.ROOT / "output/release-build/tools/ffmpeg/bin/ffmpeg.exe"
    ffmpeg.parent.mkdir(parents=True)
    ffmpeg.write_bytes(b"ffmpeg")

    def generate(exe, media):
        assert exe == ffmpeg
        media.mkdir()
        for name in ("1.MP4", "1.SRT", "2.MP4", "2.SRT", "3.JPG"):
            (media / name).write_bytes(name.encode())

    kit.make_media = generate
    kit.check_candidate = lambda path, commit: release.check_candidate(path, pins=pins, commit=commit)
    return kit, root, pins, ffmpeg


@pytest.mark.parametrize("dirty", [False, True])
def test_windows_kit_is_separate_from_candidate_and_never_grants_acceptance(kit_builder, dirty):
    kit, root, pins, _ = kit_builder
    out = root.parent / "qa"
    if dirty:
        manifest = root / "release-manifest.json"
        data = json.loads(manifest.read_text())
        data["working_tree_dirty"] = True
        manifest.write_text(json.dumps(data))
        app_zip = root / "GeoSorter-1.2.3-windows-x64.zip"
        with zipfile.ZipFile(app_zip) as app:
            files = {name: app.read(name) for name in app.namelist()}
        files["GeoSorter/release-manifest.json"] = manifest.read_bytes()
        with zipfile.ZipFile(app_zip, "w") as app:
            for name, content in files.items():
                app.writestr(name, content)
        release.write_template(root, pins=pins)
        with pytest.raises(ValueError, match="modified"):
            kit.create(root, out, commit="a" * 40)

    before = {p.name: release.digest(p) for p in root.iterdir()}
    path = kit.create(root, out, commit=None if dirty else "a" * 40)
    label = "rehearsal" if dirty else "candidate"
    assert f"-{label}-" in path.name
    assert path.with_suffix(".zip.sha256").read_text().strip() == f"{release.digest(path)}  {path.name}"
    with zipfile.ZipFile(path) as archive:
        info = json.loads(archive.read("kit.json"))
        assert info["kind"] == label
        assert info["hashes"] == {n: sha(archive.read(n)) for n in archive.namelist() if n != "kit.json"}
        assert {n[10:]: h for n, h in info["hashes"].items() if n.startswith("candidate/")} == before
        assert len([n for n in archive.namelist() if n.startswith("media/")]) == 5
        assert archive.read("Test-GeoSorter.ps1") and archive.read("README.md")
        record = json.loads(archive.read("candidate/acceptance-template.json"))
        assert {v["status"] for v in record["checks"].values()} == {"PENDING"}
    assert {p.name: release.digest(p) for p in root.iterdir()} == before
    with pytest.raises(FileExistsError):
        kit.create(root, out)


def test_windows_kit_rejects_a_different_fixture_encoder(kit_builder):
    kit, root, _, ffmpeg = kit_builder
    ffmpeg.write_bytes(b"unreviewed")
    with pytest.raises(ValueError, match="reviewed Windows media tools"):
        kit.create(root, root.parent / "qa")
