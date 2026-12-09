"""Validate one version of the deploy checklist: python docs/deploy-checklist/validate.py v3.2.0"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

d = Path(__file__).parent / (sys.argv[1] if len(sys.argv) > 1 else "v3.2.0")
e2e = json.loads((d / "e2e.json").read_text())
checks = json.loads((d / "checks.json").read_text())
errors = []

cases = {c["id"]: c for c in e2e["cases"]}
tech = {t["id"]: t for t in e2e["tech"]}
groups = {g["key"]: g for g in checks["groups"]}
items = {i["id"]: i for i in checks["items"]}
# Admin-facing copy must not say how an item is checked (F001 AC-46).
method_words = re.compile(r"探针|冒烟|层|probe|smoke", re.IGNORECASE)

if len(items) != len(checks["items"]):
    errors.append("duplicate item id in checks.json")
if set(items) != set(tech):
    errors.append(f"checks.json and e2e.json tech ids differ: {sorted(set(items) ^ set(tech))}")
for g in checks["groups"]:
    if not all(g.get(k) for k in ("key", "name", "intro", "detection")) or "其他" in g["name"]:
        errors.append(f"group {g.get('key')}: needs key/name/intro/detection, no catch-all name")

for i in checks["items"]:
    iid = i["id"]
    if not i.get("title", "").strip() or method_words.search(i["title"] + i["fix_hint"]):
        errors.append(f"{iid}: needs a title, and title/fix_hint must not name the check method")
    if i["tier"] not in ("probe", "smoke", "ui", "browser", "ops"):
        errors.append(f"{iid}: bad tier {i['tier']}")
    if i["level"] == "必备" and i["group"] is not None:
        errors.append(f"{iid}: 必备 item must not have an optional group")
    elif i["level"] == "可选" and i["group"] not in groups:
        errors.append(f"{iid}: 可选 item needs one of the {len(groups)} groups, got {i['group']}")
    elif i["level"] not in ("必备", "可选"):
        errors.append(f"{iid}: bad level {i['level']}")
    if not i["cases"] or any(c not in cases for c in i["cases"]):
        errors.append(f"{iid}: cases must be non-empty E2E ids in e2e.json, got {i['cases']}")
    if any(n not in items for n in i["needs"]):
        errors.append(f"{iid}: needs unknown id {i['needs']}")
    t = tech.get(iid)
    if t:
        if (i["level"], i["feature"]) != (t["level"], t["feature"]):
            errors.append(f"{iid}: level/feature differs from e2e.json tech")
        if sorted(i["cases"]) != sorted(t.get("covered_by", [])):
            errors.append(f"{iid}: cases differs from e2e.json tech covered_by")
        if any(iid not in cases[c]["covers"] for c in i["cases"] if c in cases):
            errors.append(f"{iid}: an E2E case in cases does not list it in covers")

for g in groups:
    if not any(i["group"] == g for i in checks["items"]):
        errors.append(f"group {g} has no items")

# needs must not form a cycle
state = {}


def visit(iid, path):
    if state.get(iid) == 1:
        errors.append(f"needs cycle: {' -> '.join(path + [iid])}")
    if state.get(iid):
        return
    state[iid] = 1
    for n in items[iid]["needs"]:
        if n in items:
            visit(n, path + [iid])
    state[iid] = 2


for iid in items:
    visit(iid, [])

if errors:
    print("\n".join(errors))
    sys.exit(1)
must = [i for i in checks["items"] if i["level"] == "必备"]
print(
    f"OK {d.name}: {len(items)} items, {len(must)} 必备 ({sum(i['tier'] != 'ops' for i in must)} run in product), "
    f"{len(items) - len(must)} 可选 in {len(groups)} groups"
)
print("tier:", dict(Counter(i["tier"] for i in checks["items"])))
print("group:", dict(Counter(i["group"] for i in checks["items"] if i["group"])))
