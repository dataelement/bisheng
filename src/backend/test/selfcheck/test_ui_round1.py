"""Round-1 UI smoke cases (F001 T024, AC-41, AC-45, AC-30).

The cases cannot run without a deployment, so this checks what can be checked statically:
every element they locate is a stable testid listed in ``src/frontend/selfcheck-testids.json``
(the frontend guard keeps those ids in the source), and every case is registered as a ``ui``
check whose checklist item names the same E2E case.
"""

import ast
import json
import re
from pathlib import Path

import pytest

from bisheng.selfcheck.domain import checklist, registry
from bisheng.selfcheck.ui_checks import CASES

UI_DIR = Path(__file__).resolve().parents[2] / "bisheng" / "selfcheck" / "ui_checks"
MANIFEST = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "selfcheck-testids.json").read_text())
ROUND1 = {case["e2e"] for case in MANIFEST["cases"]}
MANIFEST_IDS = {t["id"] for case in MANIFEST["cases"] for t in case["testids"]}
# Testid-looking strings that are not testids: a class name and attribute names read on located elements.
NOT_TESTIDS = {"text-destructive"}
ATTRIBUTE = ("data-", "aria-")
TESTID_LIKE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+-?$")
IN_SELECTOR = re.compile(r'data-testid\^?=\\?"([^"\\]+)')
MODULES = [*sorted(UI_DIR.glob("round1_*.py")), UI_DIR / "_common.py"]

registry.load_all()


def _manifest_pattern(testid: str) -> re.Pattern:
    return re.compile("^" + re.sub(r"\\\{[a-z_]+\\\}", ".+", re.escape(testid)) + "$")


PATTERNS = [_manifest_pattern(t) for t in MANIFEST_IDS]


def _used_testids(path: Path) -> set[str]:
    """String constants that are testids; an f-string part becomes ``{}``."""
    used = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
            if TESTID_LIKE.match(text.replace("{}", "x")):
                used.add(text)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            used.update(IN_SELECTOR.findall(node.value))
            if TESTID_LIKE.match(node.value) and node.value not in NOT_TESTIDS and not node.value.startswith(ATTRIBUTE):
                used.add(node.value)
    return used


def _listed(testid: str) -> bool:
    if "{}" in testid:
        built = re.compile("^" + re.escape(testid).replace(r"\{\}", ".+") + (".*" if testid.endswith("-") else "$"))
        return any(built.match(t) for t in MANIFEST_IDS) or any(
            p.match(testid.replace("{}", "x") + "x") for p in PATTERNS
        )
    if testid.endswith("-"):
        return any(t.startswith(testid) for t in MANIFEST_IDS)
    return any(p.match(testid) for p in PATTERNS)


@pytest.mark.parametrize("path", MODULES, ids=[p.name for p in MODULES])
def test_cases_locate_elements_only_by_listed_testids(path):
    unlisted = sorted(t for t in _used_testids(path) if not _listed(t))
    assert not unlisted, f"{path.name} uses testids missing from selfcheck-testids.json: {unlisted}"


def test_every_round1_case_has_exactly_one_registered_check():
    by_case = {}
    for item_id, case in CASES.items():
        by_case.setdefault(case.e2e, []).append(item_id)
    assert set(by_case) == ROUND1
    assert all(len(ids) == 1 for ids in by_case.values()), by_case


@pytest.mark.parametrize("item_id", sorted(CASES))
def test_registration_matches_the_checklist_item(item_id):
    case, spec, item = CASES[item_id], registry.get_check(item_id), checklist.items()[item_id]
    assert (spec.tier, spec.level, spec.group) == ("ui", item["level"], item["group"]) == ("ui", "必备", None)
    assert item["tier"] == "ui" and case.e2e in item["cases"]
    assert sorted(spec.needs) == sorted(item["needs"])
    assert spec.timeout >= item["est_seconds"]
    module = Path(case.__code__.co_filename)
    assert module.name.startswith("round1_") and (ast.get_docstring(ast.parse(module.read_text())) or "").startswith(
        case.e2e
    ), f"{module.name} must say which E2E case it implements"
    assert item["domain"] != "界面" and not item_id.startswith("UI-"), "page checks report under their business domain"


@pytest.mark.parametrize("path", MODULES, ids=[p.name for p in MODULES])
def test_cases_never_approve_and_never_type_a_password(path):
    # AC-30: nobody approves; decision 12: the bot's session is issued, its password never typed.
    used = _used_testids(path)
    assert "approval-approve" not in used
    assert "login-password" not in used or ".fill(" not in path.read_text()


def test_the_guard_catches_an_unlisted_testid(tmp_path):
    module = tmp_path / "round1_fake.py"
    module.write_text('def case(ui):\n    ui.page.get_by_test_id("brand-logo").click()\n')
    assert not _listed("brand-logo") and "brand-logo" in _used_testids(module)
    assert _listed("tool-group-{}") and _listed("flow-var-node-{}_") and _listed("artifact-download-")


class _Stream:
    """A message list whose text grows for a few polls, then stops."""

    def __init__(self, chunks):
        self.chunks, self.polls = chunks, 0

    def count(self):
        return 1

    def inner_text(self):
        return "".join(self.chunks[: min(self.polls, len(self.chunks))])

    def wait_for_timeout(self, ms):
        self.polls += 1


def test_wait_reply_returns_the_new_text_once_it_stops_changing(monkeypatch):
    from bisheng.selfcheck.ui_checks import _common
    from bisheng.selfcheck.ui_checks.ctx import CaseFailed

    monkeypatch.setattr(_common, "SETTLE_SECONDS", 0)
    stream = _Stream(["你好", "我是", "自检助手"])
    assert _common.wait_reply(stream, stream, "你好", timeout=5) == "我是自检助手"

    stream = _Stream(["问题", "答案"])
    with pytest.raises(CaseFailed, match="selfcheckdocx7q4m"):
        _common.wait_reply(stream, stream, "问题", timeout=5, expect="selfcheckdocx7q4m")

    monkeypatch.setattr(_common, "POLL_MS", 0)
    with pytest.raises(CaseFailed, match="没有得到完整的回答"):
        _common.wait_reply(_Stream([]), _Stream([]), "", timeout=0.01)
