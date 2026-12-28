"""Generate the GUI fallback snapshot from the backend upload policy source.

The runtime GUI list still comes from /env.uns_support. The snapshot keeps
legacy-server fallback and media classification in frontend-only Docker builds.
"""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/backend/bisheng/knowledge/domain/upload_types.json"
TARGET = ROOT / "src/frontend/client/src/pages/knowledge/knowledgeUploadTypes.generated.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = SOURCE.read_bytes()
    if args.check:
        if not TARGET.is_file() or TARGET.read_bytes() != expected:
            raise SystemExit("Upload type snapshot is stale; run scripts/generate-knowledge-upload-types.py")
    else:
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        TARGET.write_bytes(expected)


if __name__ == "__main__":
    main()
