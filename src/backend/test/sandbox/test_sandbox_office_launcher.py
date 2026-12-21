"""Office pipes stay inside the runner's private session, including spaced paths."""

import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("private_tmp", [True, False])
def test_office_launcher_preserves_arguments_and_selects_private_ipc(tmp_path, private_tmp):
    root = Path(__file__).resolve().parents[4]
    launcher = (root / "docker/bisheng-sandbox/soffice").read_text()
    for name, path in [("binary", "/usr/lib/libreoffice/program/soffice.bin"), ("legacy", "/usr/bin/soffice")]:
        executable = tmp_path / name
        executable.write_text(
            "#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps({'program': "
            + repr(name)
            + ", 'arguments': sys.argv[1:]}))\n"
        )
        executable.chmod(0o755)
        launcher = launcher.replace(path, shlex.quote(str(executable)))
    script = tmp_path / "soffice"
    script.write_text(launcher)
    directory = tmp_path / "private temp"
    directory.mkdir()
    args = ["--headless", "-env:UserInstallation=file:///a profile", "a file.xlsx"]
    completed = subprocess.run(
        ["sh", str(script), *args],
        env={**os.environ, "TMPDIR": str(directory) if private_tmp else ""},
        capture_output=True,
        text=True,
        check=True,
    )
    result = json.loads(completed.stdout)
    assert result == {
        "program": "binary" if private_tmp else "legacy",
        "arguments": [f"-env:OSL_SOCKET_PATH={directory}", *args] if private_tmp else args,
    }
