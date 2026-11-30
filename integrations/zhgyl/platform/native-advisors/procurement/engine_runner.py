#!/usr/bin/env python3
"""Credential-free subprocess boundary for the existing deterministic engine."""
import importlib
import json
from pathlib import Path
import sys


def main():
    if len(sys.argv) != 2:
        return 2
    scripts = Path(sys.argv[1]).resolve()
    if scripts.is_symlink() or not (scripts / "procurement.py").is_file():
        return 2
    sys.path.insert(0, str(scripts))
    procurement = importlib.import_module("procurement")
    raw = sys.stdin.buffer.read(65537)
    if len(raw) > 65536:
        return 2
    request = json.loads(raw)
    result = procurement.run(request)
    sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
