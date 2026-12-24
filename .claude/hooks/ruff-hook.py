"""Claude Code PostToolUse: fix one backend file and report remaining diagnostics."""

import json
import os
import subprocess
import sys
from pathlib import Path


def common_dir(root):
    return subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=root)


def main():
    event = json.load(sys.stdin)
    raw = event.get("tool_input", {}).get("file_path")
    if not raw or not raw.endswith(".py"):
        return

    project = Path(os.environ["CLAUDE_PROJECT_DIR"]).resolve()
    path = (Path(event.get("cwd") or project) / raw).resolve()
    if path.suffix != ".py" or not path.is_file() or ".venv" in path.parts:
        return

    # Trust only registered checkouts; a nested repository owns its own files.
    root = next((p for p in path.parents if (p / ".git").exists()), None)
    if not root or root / "src/backend" not in path.parents:
        return
    listing = subprocess.check_output(["git", "worktree", "list", "--porcelain", "-z"], cwd=project)
    roots = [Path(os.fsdecode(s[9:])) for s in listing.split(b"\0") if s.startswith(b"worktree ")]
    # A stale worktree registration may now point at an unrelated checkout.
    if root not in roots or (root != project and common_dir(root) != common_dir(project)):
        return

    backend = root / "src/backend"
    ruff = project / "src/backend/.venv/bin/ruff"
    if not ruff.is_file():
        # A linked checkout may have no virtualenv. Git lists the main checkout first.
        ruff = roots[0] / "src/backend/.venv/bin/ruff"
    if not os.access(ruff, os.X_OK):
        sys.exit(f"Ruff unavailable: {ruff}. Run uv sync --frozen in src/backend.")

    def check(fix):
        # Allow common Chinese punctuation only in this hook, not in the shared Ruff configuration.
        punctuation = 'lint.allowed-confusables = ["，", "；", "：", "？", "（", "）", "！"]'  # noqa: RUF001
        cmd = [ruff, "check", fix, "--no-unsafe-fixes", "--output-format=json", "--config", punctuation, "--", path]
        result = subprocess.run(cmd, cwd=backend, stdout=subprocess.PIPE, text=True)
        if result.returncode not in (0, 1):
            sys.exit(f"Ruff check failed (exit {result.returncode}): {path}")
        diagnostics = json.loads(result.stdout)
        if result.returncode and not diagnostics:
            sys.exit(f"Ruff check failed without diagnostics: {path}")
        return diagnostics

    # Format after fixes (e.g. removing imports). Invalid syntax is a diagnostic, not a formatter failure.
    issues = check("--fix")
    if not any(i["code"] == "invalid-syntax" for i in issues):
        subprocess.run([ruff, "format", "--quiet", "--", path], cwd=backend, check=True)
        if issues:
            issues = check("--no-fix")  # Formatting can move or resolve diagnostics.
    if not issues:
        return

    issues.sort(key=lambda i: i["code"] not in {"invalid-syntax", "F821"})
    lines = [f"Ruff: {path} ({len(issues)} remaining, showing up to 10)"]
    for item in issues[:10]:
        loc = item["location"]
        lines.append(f"{loc['row']}:{loc['column']} {item['code']} {item['message'][:200]}")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "\n".join(lines)}}))


if __name__ == "__main__":
    main()
