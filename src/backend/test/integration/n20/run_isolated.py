"""Issue170 isolated runner: normal imports, no parent mock conftest."""

import argparse
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-deps", default=os.environ.get("BISHENG_N20_TEST_DEPS"))
    parser.add_argument("--config", default=os.environ.get("BISHENG_N20_CONFIG"))
    args, pytest_args = parser.parse_known_args()
    scratch = BACKEND.parents[1] / ".scratch-backup"
    unit_config = Path(args.config).resolve() if args.config else scratch / "n20-empty-config.yaml"
    if not args.config and not unit_config.exists():
        scratch.mkdir(parents=True, exist_ok=True)
        unit_config.write_text("{}\n", encoding="utf-8")
    if unit_config.read_bytes().strip() != b"{}":
        raise RuntimeError("n20_reviewed_empty_unit_config_required")
    os.environ.update(
        config=str(unit_config),
        BISHENG_RUN_N20_DB_TESTS="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        COVERAGE_CORE="pytrace",
    )
    sys.stdout.reconfigure(line_buffering=True)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(BACKEND))
    if args.test_deps:
        sys.path.append(str(Path(args.test_deps).resolve()))
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    import pytest
    from evidence_log import EvidenceLog

    evidence = EvidenceLog(BACKEND)
    print("N20 structured evidence log: " + str(evidence.path))
    try:
        return pytest.main(
            [
                "-p",
                "pytest_asyncio.plugin",
                "--confcutdir=" + str(here),
                str(here),
                "-q",
                "-s",
                "--tb=short",
                *pytest_args,
            ],
            plugins=[evidence],
        )
    finally:
        evidence.close()


if __name__ == "__main__":
    raise SystemExit(main())
