"""Opt-in smoke test of the extracted Linux release with disposable media."""

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import tarfile
import time
import tomllib
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures"


def test_linux_release(tmp_path):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    archive = ROOT / f"output/linux-releases/GeoSorter-{version}-linux-x64.tar.gz"
    with archive.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    assert archive.with_suffix(".gz.sha256").read_text() == f"{sha}  {archive.name}\n"
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "fresh install", filter="data")
    bundle = tmp_path / "fresh install/GeoSorter"
    assert json.loads((bundle / "release-manifest.json").read_text())["version"] == version
    assert (bundle / "LICENSE").is_file() and (bundle / "README.md").is_file()
    assert (bundle / "third-party/python/LICENSE.txt").is_file()
    assert any((bundle / "third-party/frontend").rglob("LICENSE*"))
    assert not list(bundle.rglob("geosorter.toml"))
    assert not list(bundle.rglob("direct_url.json"))
    for library in ("libstdc++.so.6", "libgcc_s.so.1", "libz.so.1"):
        assert not (bundle / "_internal" / library).exists()

    # Run outside the checkout with no virtualenv, user config or existing catalog.
    exe = bundle / "geosorter"
    env = {"HOME": str(tmp_path), "PATH": os.defpath, "LANG": "C.UTF-8"}

    def cli(*args):
        return subprocess.check_output([exe, *args], cwd=tmp_path, env=env, text=True, timeout=60)

    assert cli("version").strip() == version
    inbox, library = tmp_path / "test inbox", tmp_path / "test library"
    inbox.mkdir()
    library.mkdir()
    video = FIXTURES / "media/h265_tiny.mp4"
    copied = inbox / "DJI_0001.MP4"
    sidecar = copied.with_suffix(".SRT")
    shutil.copyfile(video, copied)
    shutil.copyfile(video.with_suffix(".SRT"), sidecar)
    cli("init-config")
    with (tmp_path / ".config/geosorter/geosorter.toml").open("a", encoding="utf-8") as config:
        config.write(f'\ninbox_path = "{inbox}"\nlibrary_root = "{library}"\nproxy_hwaccel = "none"\n')
    cli("bootstrap", "--from", FIXTURES / "geonames", "--no-download")
    cli("organize", "--yes")
    assert not copied.exists() and not sidecar.exists()
    assert "checked 2, ok 2" in cli("verify-library")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([exe, "serve", "--port", str(port)], cwd=tmp_path, env=env)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=15) as client:
            deadline = time.monotonic() + 30
            while True:
                assert server.poll() is None, "Packaged server exited during startup"
                try:
                    html = client.get("/").raise_for_status().text
                    break
                except httpx.ConnectError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)
            assert '<div id="root">' in html
            script = re.search(r'src="(/assets/[^"]+\.js)"', html)
            assert script and "javascript" in client.get(script[1]).raise_for_status().headers["content-type"]
            (feature,) = client.get("/api/library").raise_for_status().json()["features"]
            path = quote(feature["properties"]["path"])
            assert client.get("/api/media/" + path).raise_for_status().content == video.read_bytes()
            assert b"avc1" in client.get("/api/video/" + path).raise_for_status().content
    finally:
        server.terminate()
        server.wait(timeout=20)
    cli("undo", "--yes")
    assert copied.read_bytes() == video.read_bytes()
    assert sidecar.read_bytes() == video.with_suffix(".SRT").read_bytes()
