"""Run with python3 -I .claude/hooks/test_ruff_hook.py (Git 2.42+ and backend Ruff)."""

import json
import os
import subprocess
import tempfile
from pathlib import Path


def test_ruff_hook():
    hooks = Path(__file__).resolve().parent
    settings = json.loads((hooks.parent / "settings.json").read_text())
    entry = settings["hooks"]["PostToolUse"][0]
    hook = entry["hooks"][0]
    assert entry["matcher"] == "Write|Edit" and not hook.get("async")

    with tempfile.TemporaryDirectory(prefix="ruff hook ") as tmp:
        home = Path(tmp).resolve()
        project, linked, other = home / "repo", home / "linked tree", home / "other"
        env = {"HOME": tmp, "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        for repo in (project, other):
            subprocess.run(["git", "init", "-q", repo], env=env, check=True)
        subprocess.run(
            ["git", "worktree", "add", "-q", "--orphan", "-b", "test", linked], cwd=project, env=env, check=True
        )
        for repo in (project, linked):
            (repo / ".claude").mkdir()
            (repo / ".claude/hooks").symlink_to(hooks)
        backend = project / "src/backend"
        ruff = backend / ".venv/bin/ruff"
        ruff.parent.mkdir(parents=True)
        ruff.symlink_to(hooks.parents[1] / "src/backend/.venv/bin/ruff")
        (backend / "ruff.toml").write_text('lint.select = ["F", "RUF"]\n')

        def run(path, tool="Edit", cwd=project, success=True):
            payload = {"tool_name": tool, "tool_input": {"file_path": str(path)}, "cwd": str(cwd)}
            result = subprocess.run(
                ["bash", "-c", hook["command"]],
                cwd=cwd,
                env={**env, "CLAUDE_PROJECT_DIR": str(cwd)},
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if not success:
                assert result.returncode != 0 and result.stderr and not result.stdout, result
                return result.stderr
            assert result.returncode == 0 and not result.stderr, result
            if result.stdout:
                output = json.loads(result.stdout)["hookSpecificOutput"]
                assert output["hookEventName"] == "PostToolUse"
                return output["additionalContext"]
            return ""

        sample = backend / "sample file.py"
        source = "import sys\nx=1\n"
        sample.write_text(source)
        assert not run(sample, "Write") and sample.read_text() == "x = 1\n"
        punctuation = "结果：好，继续（测试）！确认？是；"  # noqa: RUF001
        sample.write_text(f's="{punctuation}"\n')
        assert not run(sample) and sample.read_text() == f's = "{punctuation}"\n'
        sample.write_text('s="p\N{CYRILLIC SMALL LETTER A}ypal"\n' * 12 + "x=missing\n")
        context = run(sample)
        assert "13:5 F821" in context and "RUF001" in context and len(context.splitlines()) == 11
        sample.write_text("x = (\n")
        assert "invalid-syntax" in run(sample) and sample.read_text() == "x = (\n"

        sibling = linked / "src/backend/sample.py"
        sibling.parent.mkdir(parents=True)
        (sibling.parent / "ruff.toml").write_text('format.quote-style = "single"\n')
        for cwd in (project, linked):
            sibling.write_text('s="text"\n')
            assert not run(sibling, cwd=cwd) and sibling.read_text() == "s = 'text'\n"

        outside = other / "src/backend/external.py"
        escape = backend / "escape.py"
        escape.symlink_to(outside)
        for path in (
            outside,
            home / "temp.py",
            project / "src/backend2/test.py",
            backend / ".venv/test.py",
            backend / "a.txt",
        ):
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(source)
            assert not run(path) and path.read_text() == source
        assert not run(escape) and outside.read_text() == source

        # A moved worktree can leave a registered path now occupied by an unrelated repo.
        linked.rename(home / "moved")
        subprocess.run(["git", "init", "-q", linked], env=env, check=True)
        sibling.parent.mkdir(parents=True)
        sibling.write_text(source)
        assert not run(sibling) and sibling.read_text() == source

        (backend / "ruff.toml").write_text("bad toml!")
        assert "Ruff check failed" in run(sample, success=False)
        ruff.unlink()  # Only the temporary symlink.
        assert "Ruff unavailable" in run(sample, success=False)


if __name__ == "__main__":
    test_ruff_hook()
    print("Ruff hook checks passed")
