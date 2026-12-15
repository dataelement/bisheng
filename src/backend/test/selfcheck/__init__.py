from pathlib import Path

_VERSIONS = Path(__file__).resolve().parents[4] / "docs" / "deploy-checklist"
# The newest version directory, so the tests follow the checklist when a version is added.
CHECKLIST_DIR = max(_VERSIONS.glob("v[0-9]*"), key=lambda d: [int(n) for n in d.name[1:].split(".")])
