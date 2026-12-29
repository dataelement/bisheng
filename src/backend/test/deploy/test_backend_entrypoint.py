"""Check the API startup command boundary without starting the platform."""

import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
STARTUP_COMMANDS = [
    "python scripts/initialize_installation.py --apply",
    "alembic upgrade head",
    "python -m bisheng.app_runtime.domain.services.system_profile_service",
    "uvicorn",
]


class TestBackendEntrypoint(unittest.TestCase):
    def test_api_seeds_runtime_profiles_after_migrations_and_before_uvicorn(self):
        for entrypoint in ("src/backend/entrypoint.sh", "docker/bisheng/entrypoint.sh"):
            for fail_at, expected_count, expected_status in (
                ("", 4, 0),
                (STARTUP_COMMANDS[1], 2, 1),
                (STARTUP_COMMANDS[2], 3, 7),
            ):
                with (
                    self.subTest(entrypoint=entrypoint, fail_at=fail_at),
                    tempfile.TemporaryDirectory() as directory,
                ):
                    temp = Path(directory)
                    stub = temp / "stub"
                    stub.write_text(
                        "#!/bin/sh\n"
                        'command="${0##*/} $*"\n'
                        'if [ "${0##*/}" = uvicorn ]; then command=uvicorn; fi\n'
                        'printf "%s\\n" "$command" >> "$CALL_LOG"\n'
                        'if [ "$command" = "$FAIL_COMMAND" ]; then exit 7; fi\n'
                    )
                    stub.chmod(0o755)
                    for name in ("python", "alembic", "uvicorn"):
                        (temp / name).symlink_to(stub)
                    log = temp / "calls"
                    result = subprocess.run(
                        ["/bin/sh", str(ROOT / entrypoint), "api"],
                        cwd=temp,
                        env={"PATH": str(temp), "CALL_LOG": str(log), "FAIL_COMMAND": fail_at},
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(log.read_text().splitlines(), STARTUP_COMMANDS[:expected_count])
                    self.assertEqual(result.returncode, expected_status, result.stderr)


if __name__ == "__main__":
    unittest.main()
