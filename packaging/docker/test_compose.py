"""Opt-in smoke test using a disposable Compose project and fixture copies."""

import os
import shutil
import subprocess
import uuid
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


def test_compose(tmp_path):
    inbox, library = tmp_path / "test inbox", tmp_path / "test library"
    inbox.mkdir()
    library.mkdir()
    uid = os.getuid() if os.name == "posix" else 1000
    if uid == 0:
        # A root-run test still needs a non-root container with writable mounts.
        uid = 1000
        os.chown(inbox, uid, -1)
        os.chown(library, uid, -1)
    video = FIXTURES / "media" / "h265_tiny.mp4"
    copied = inbox / "DJI_0001.MP4"
    sidecar = copied.with_suffix(".SRT")
    shutil.copyfile(video, copied)
    shutil.copyfile(video.with_suffix(".SRT"), sidecar)

    project = f"geosorter-test-{uuid.uuid4().hex}"
    env = dict(
        os.environ,
        GEOSORTER_INBOX=inbox.as_posix(),
        GEOSORTER_LIBRARY=library.as_posix(),
        GEOSORTER_PORT="0",
        GEOSORTER_UID=str(uid),
    )

    def compose(*args):
        result = subprocess.run(
            ["docker", "compose", "-f", "compose.yaml", "-p", project, *args],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            encoding="utf-8",
        )
        if result.returncode:
            print(result.stdout)
            result.check_returncode()
        return result.stdout.strip()

    def start():
        compose("up", "--wait", "--wait-timeout", "90", "--force-recreate")
        address = compose("port", "geosorter", "8000")
        assert address.startswith("127.0.0.1:")
        assert "Downloading and indexing" not in compose("logs", "geosorter")
        return httpx.Client(base_url=f"http://{address}", trust_env=False, timeout=15)

    cli = ("exec", "-T", "geosorter", "geosorter")
    try:
        # Seed the volume offline before the server starts. This also exercises
        # writable config and reuse of an existing place database.
        places = f"{FIXTURES.as_posix()}/geonames:/places:ro"
        run = ("run", "--rm", "--build", "-T", "-v", places, "geosorter")
        compose(*run, "geosorter", "bootstrap", "--from", "/places", "--no-download")
        with start() as client:
            assert '<div id="root">' in client.get("/").raise_for_status().text
            assert client.get("/api/inbox").json() == {"files": 2, "captures": 1}
            compose(*cli, "organize", "--yes")
            assert not copied.exists() and not sidecar.exists()
            assert "checked 2, ok 2" in compose(*cli, "verify-library")

        with start() as client:
            (feature,) = client.get("/api/library").json()["features"]
            path = feature["properties"]["path"]
            assert (library / path).read_bytes() == video.read_bytes()
            assert client.get("/api/media/" + quote(path)).content == video.read_bytes()
            proxy = client.get("/api/video/" + quote(path)).raise_for_status()
            assert b"avc1" in proxy.content
            compose(*cli, "undo", "--yes")
            assert copied.read_bytes() == video.read_bytes()
            assert sidecar.read_bytes() == video.with_suffix(".SRT").read_bytes()
            assert client.get("/api/library").json()["features"] == []
    finally:
        compose("down", "--volumes", "--rmi", "local")
