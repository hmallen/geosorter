"""Exercise the Windows transfer scripts with disposable keys and fake builds."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

SCRIPT = Path(__file__).parents[1] / "packaging" / "Transfer-WindowsBuild.ps1"
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not shutil.which("pwsh"),
                                reason="Windows runner and PowerShell required")


@pytest.fixture
def transfer(tmp_path):
    script = tmp_path / "packaging" / SCRIPT.name
    script.parent.mkdir()
    shutil.copyfile(SCRIPT, script)
    releases = tmp_path / "output" / "releases"
    releases.mkdir(parents=True)
    (releases / "sample.bin").write_bytes(b"unsigned candidate")
    env = dict(os.environ, GITHUB_REPOSITORY="hmallen/geosorter",
               GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main",
               GITHUB_REF_PROTECTED="true", GITHUB_RUN_ID="42", GITHUB_SHA="a" * 40,
               WINDOWS_HANDOFF_KEY=os.urandom(32).hex(), RUNNER_TEMP=str(tmp_path))

    def run(mode, **changes):
        return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script), mode],
                              env={**env, **changes}, cwd=tmp_path, timeout=40, capture_output=True)

    return run


def test_handoff_binds_run_revision_and_bytes(tmp_path, transfer):
    packet = tmp_path / "unsigned.aes"
    restored = tmp_path / "output/release-build/unsigned/sample.bin"
    for rejected in (dict(GITHUB_EVENT_NAME="pull_request"), dict(GITHUB_REF_PROTECTED="false"),
                     dict(GITHUB_REF="refs/heads/other"), dict(WINDOWS_HANDOFF_KEY="")):
        assert transfer("Seal", **rejected).returncode
        assert not packet.exists()
    transfer("Seal").check_returncode()
    original = packet.read_bytes()
    assert b"unsigned candidate" not in original
    assert transfer("Open", GITHUB_RUN_ID="43").returncode
    assert transfer("Open", GITHUB_SHA="b" * 40).returncode
    packet.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    assert transfer("Open").returncode
    assert not restored.exists()
    packet.write_bytes(original)
    transfer("Open").check_returncode()
    assert restored.read_bytes() == b"unsigned candidate"


def test_final_deliveries_require_the_recipient_key(tmp_path, transfer):
    import base64

    openssl = Path(os.environ["ProgramFiles"]) / "Git/usr/bin/openssl.exe"
    if not openssl.is_file():
        pytest.skip("Git for Windows OpenSSL required")
    kit = tmp_path / "output/desktop-qa/kit.zip"
    kit.parent.mkdir()
    kit.write_bytes(b"sample QA kit")
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
                    "-subj", "/CN=Test", "-keyout", "test.key", "-outform", "DER", "-out", "cert.der"],
                   cwd=tmp_path, check=True, capture_output=True, timeout=30)
    cert = base64.b64encode((tmp_path / "cert.der").read_bytes()).decode("ascii")
    for mode in ("QA", "Signed"):
        transfer(mode, WINDOWS_KIT_RECIPIENT=cert).check_returncode()
        name = f"GeoSorter-{mode.lower()}.cms"
        subprocess.run([openssl, "cms", "-decrypt", "-binary", "-inform", "DER", "-in", name,
                        "-inkey", "test.key", "-out", mode + ".zip"], cwd=tmp_path, check=True, timeout=30)
    assert (tmp_path / "QA.zip").read_bytes() == kit.read_bytes()
    with zipfile.ZipFile(tmp_path / "Signed.zip") as bundle:
        assert bundle.read("sample.bin") == b"unsigned candidate"
