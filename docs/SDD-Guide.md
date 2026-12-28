# SDD Guide — Spec-Driven Development Workflow

> The full spec for how features get built in BiSheng. Root `AGENTS.md §6` is the quick-reference flow; **this file is the authoritative detail and the single source for the workflow**.
> Architecture laws every feature must obey → `docs/constitution.md`. Document templates → `features/_templates/`.
>
> **Status convention**: items marked **✅** are live today; **🚧** are planned and **must not be assumed active**. Full status list → §8.

---

## 0. Background & rationale

This workflow replaced an earlier "scattered / duplicated / mixed" doc setup. Three moves:
1. **One source per fact** — laws in `constitution.md`, architecture in `docs/architecture/`, coding conventions in each `AGENTS.md`. No fact has two homes.
2. **Load on demand** — sub-project rules auto-load by directory (editing backend loads `src/backend/AGENTS.md`, etc.), so context isn't flooded.
3. **A harness** — so the agent runs long stretches unattended (self-checks, self-fixes), and the human stays on key decisions + final judgement.

**Key lesson (why the ✅/🚧 split exists):** an "architecture guard" everyone assumed was running had in fact been **silently dead for months** (non-existent hook variable + a hardcoded path to someone else's machine). It was caught only by deliberately triggering a violation and checking. → **Never trust "should be running"; verify "is running."** Every harness piece below is therefore marked live or planned, and planned ones are not to be relied on.

---

## 1. Pick the track (流程分级) ✅

Not every change runs the full pipeline. Match track to scope:

| Track | When | Steps |
|---|---|---|
| **Hotfix / trivial** | bug fix, copy/text change, dep bump, ≲ 1 file of logic, **no contract change** | branch → fix → arch-guard + smoke pass → one hotfix review (see below) → merge. No spec/design/tasks. |
| **Small feature** | single module, no cross-feature contract, low uncertainty | lightweight `spec.md` (AC list) → implement → `/e2e-test` → review. Decisions/gotchas: record in the PR, or a short `design.md` if non-trivial. |
| **Full SDD** | new capability, cross-module, new/changed contract, or touches a constitution clause | full pipeline (§2) |

**Rule of thumb**: if you'd change a **contract others depend on** or **revisit a law in the [constitution](constitution.md)**, use Full SDD. When unsure, ask the user which track.

**Hotfix review:** For low-risk changes, review the diff against the target branch and check affected callers. No review skill is required. Hotfixes with higher risk, such as changes affecting permission checks, tenant isolation, or stored data, still use `/sdd-code-review` if they qualify for the hotfix track.

**Small changes:** fix the requested behavior and directly affected code. Handle unrelated cleanup separately. For low-risk copy or style edits, check the affected page or locales. See [frontend local checks](../src/frontend/AGENTS.md) for edits to existing translations. For a behavior change, run the most relevant existing check and add a regression case when the existing checks miss a meaningful risk. Changes affecting permissions, tenant isolation, or stored data need a targeted check of the relevant denial, isolation, or failure path. Run the selected track's local checks. CI requirements are unchanged.

### 1.1 Ponytail in the development workflow

These skills are optional. For routine features, bug fixes, copy and style edits, follow the [implementation principles](../AGENTS.md) without loading a Ponytail skill unless requested. The table uses Codex's explicit skill names.

| When | Skill | How to use it |
|---|---|---|
| Simplifying a complex refactor or architecture | [`$ponytail`](../.claude/skills/ponytail/SKILL.md) | Identify reusable code and remove unnecessary layers. |
| User requests a code review | [`$ponytail-review`](../.claude/skills/ponytail-review/SKILL.md) | Review the diff and its callers. This does not replace a required `/sdd-code-review`. |
| Preparing a refactor | [`$ponytail-audit`](../.claude/skills/ponytail-audit/SKILL.md) | Name one module or workflow. Use the ranked findings to decide what to include in the refactor. |
| Planning maintenance | [`$ponytail-debt`](../.claude/skills/ponytail-debt/SKILL.md) | List existing `shortcut:` comments and check whether their limits or upgrade triggers have been reached. |
| Looking up the upstream evidence | [`$ponytail-gain`](../.claude/skills/ponytail-gain/SKILL.md) | View Ponytail's published benchmark. Its figures describe the upstream experiment. |
| Looking up commands | [`$ponytail-help`](../.claude/skills/ponytail-help/SKILL.md) | View the commands for this project installation. |

The project ships the skill files only. You can also invoke a skill explicitly in chat. For a different level, state it in the request, for example `$ponytail lite`.

### 1.2 Self-check impact

The product ships a self-check that customers run on their own deployment. Its items call internal services, tables and settings directly, so a feature change can make an item wrong or outdated. This applies to every track, including hotfixes.

- **Who changes it:** whoever changes the feature updates the affected items in the same commit. QA maintains the acceptance cases. See [the checklist README](deploy-checklist/README.md) for ownership, file formats and when a new item is worth adding.
- **When it is affected:** the change touches an API, service, table, setting, default value or page that an item checks, or it adds something that breaks easily when a deployment is misconfigured.
- **How to find the items:** run `git diff --name-only <base> | python3 docs/deploy-checklist/validate.py --affected`. It matches changed files with each item's `code_refs`. An empty result is a hint, not proof: also search `checks.json` for the API path or setting name you changed.
- **Acceptance cases:** CI does not check the text of a case. If the change renames, moves or changes the default of something that users see (a label, menu, page or setting), search `e2e.json` for the old text. Update the affected steps, expected results and failure hints in the same commit, and tell QA which case IDs changed.
- **Where to record it:** the `自检影响` section of `tasks.md`, or the checkbox in the pull request when the track has no `tasks.md`.

---

## 2. Full pipeline

Keep `spec.md`, `design.md`, `test-cases.md`, and `tasks.md` under `features/v{X.Y.Z}/{NNN}-{name}/`. Start from [the feature templates](../features/_templates/).

```
0. (version's first feature only) release-contract.md  +  read docs/constitution.md
1. Spec Discovery (agent explores code, asks one key decision at a time)  →  ★ user confirms
2. spec.md  (What only; no tech stack; [待澄清] markers; EARS-style testable AC 🚧)
        →  /sdd-review <dir> spec  →  ★ user confirms
3. design.md  (only this feature's How; global laws → reference constitution)
        →  /sdd-review <dir> design  (Constitution Check gate, §5)  →  ★ user confirms
        →  generate and validate test-cases.md (QA reference, see §2.1)
4. tasks.md  (vertical slices; dependency waves 🚧)  →  /sdd-review <dir> tasks
5. branch: feat/<version>/{NNN}-{name}   (create EARLY — docs + code live on the branch)
6. implement  →  /task-review <dir> <id>  →  check off
        — harness auto-catches violations & runs smoke (§6); deviations handled per §4
7. /e2e-test <dir>   (mandatory; frontend = Playwright 🚧)
8. /sdd-code-review --base <main>   (+ CI auto-review 🚧)
9. merge
```

### 2.1 QA reference cases after design confirmation

In Full SDD, after the user confirms `design.md` and before drafting `tasks.md`, open the [QA case template](../features/_templates/test-cases.md) and use it as the starting file for `test-cases.md` in the feature directory. Use the confirmed spec for expected outcomes and the confirmed design for entry points, permissions, setup, and observation methods. This document is for test engineers to reference. Drafting adds no approval gate. This step produces written cases only. It does not generate scripts, execute cases, or feed the cases into `tasks.md`, the harness, development acceptance, or `/e2e-test`.

1. **Use confirmed acceptance criteria as the oracle.** Map each case ID to one or more `AC-NN` references outside the case table. Select scenarios where a missed defect has a clear consequence, such as the main business path, role boundaries, data isolation, or recovery. Avoid cloning a case for every AC when another case already verifies the behavior. Treat unresolved product decisions as questions for the spec.
2. **Separate the target from the evidence inspected.** Record the target version and the spec revision. If code is checked to verify an existing entry point, permission rule, data setup, or observation method, record the branch or ref, commit, and relevant file or symbol. Before implementation, label new behavior as spec-based and mark any unknown entry point, test data setup, or observation method as `待研发确认`. If target code is unavailable, state which assumptions could not be verified. If code and spec differ, record the discrepancy outside the table and keep the confirmed spec's expected result.
3. **Write cases QA can assess and prepare.** Use one independently judgeable behavior per row, numbered steps and observable expected results. Put shared test data, role mappings, setup and cleanup instructions outside the table. Assign P0–P2 by business risk. Review each case for preparable prerequisites and an observable outcome, and list any remaining gaps by case ID.
4. **Check the saved file before reporting completion.** Under `具体测试用例`, compare the header with the template for exact names and order. Verify that the separator and every case row have eight cells and that each new row ends in `待执行 | —`. These result columns are required even for reference-only cases. Repair any mismatch and recheck the saved file before handing it off. Use an alternate layout only if the user explicitly requests one.

Before handing off the cases, verify that the setup and observation methods reflect the confirmed design.

- **Make affected cases easier to execute.** Update entry points, role and permission setup, test data preparation, cleanup, and how QA can observe results where the design clarifies them. Check important failure and recovery paths and add a separate case when it covers a meaningful risk within an existing AC.
- **Preserve the expected business outcome.** Use `spec.md` as the source of expected behavior. Record design references outside the eight-column table and distinguish planned behavior from verified implementation. Keep unresolved setup or observation gaps marked `待研发确认`. If the design conflicts with a confirmed AC, record the conflict and follow the existing confirmation rules in §3.
- **Record the outcome.** Note the design revision reviewed and the affected case IDs, or record that no updates were needed. Preserve existing IDs and rerun the saved-file format check for any updates.

If an approved spec change affects a case, update the affected rows and preserve their IDs. If QA later requests verification against a target build, verify that build's ref and update the evidence and setup notes. Neither update adds a development gate.

---

## 3. Pause points (★) — human-in-the-loop ✅

★ = a **mandatory stop; the agent cannot skip it**. Key decisions can't be made by the machine alone.

Three fixed ★: after Spec Discovery, after `spec.md`, after `design.md`.

**Fourth, dynamic ★ — deviation re-confirmation:** during implementation, if a deviation **overturns something the user already signed off on** (a spec AC, or a design decision), **stop and re-confirm** — don't silently rewrite an agreed decision.
- Overturns a signed-off decision → **stop, re-confirm** (human–AI alignment is broken; re-align).
- Minor implementation detail only → just update `design.md` + note it, no stop.

> Note: the fourth ★ currently relies on agent/human discipline — there's no tooling enforcing it yet (🚧).

(`tasks.md` has no ★ — it's an execution checklist; `/sdd-review tasks` is enough.)

---

## 4. Document roles & the design philosophy ✅

| Document | Answers | Update rule |
|----------|---------|-------------|
| `spec.md` | What & acceptance criteria | Only when requirements change |
| `test-cases.md` | Written business test cases for QA reference | Generate after design confirmation and before task breakdown. Update affected cases when approved requirements or verified setup details change |
| `design.md` | Why this How + today's-state snapshot | **Overwrite in place** — always reflects today |
| `tasks.md` | What was done, in what order | Append — running log |

**The design.md philosophy (important):**

`design.md` keeps **only today's state** — overwrite it, never keep old-design snapshots. The next person reads the latest and nothing older. **BUT** for every key decision it must record:
- **why this option, not the rejected alternatives** (and *when to reconsider*), and
- **known gotchas** — "tried A, breaks on X, so B" (the §5「已知坑」 section).

This is **not** history-keeping — it's a **guardrail so the next person doesn't re-walk a proven dead end.**

> Example (F028): PDF engine switched libreoffice → chromium. If design kept only "uses chromium", someone would later ask "why not the simpler libreoffice?" and revert — back into the table-layout breakage. The decision record + gotcha blocks that. **Keep the reason, drop the old snapshot.**

**Deviation log (`tasks.md §实际偏差记录`) — lightweight:** the reasoning lives in `design.md`; the tasks log needs only a one-line pointer ("T7 deviated → updated design decision 6"), or rely on the PR. **Never duplicate design's argument in two places.**

---

## 5. Constitution gate

`/sdd-review design` uses the [design review checklist](../.claude/skills/sdd-review/references/design-checklist.md) to check the design against the current [constitution](constitution.md). The checklist treats a violation as a blocker.

---

## 6. Harness — what's automatic during implementation

The harness lets the agent run a long stretch without the human relaying results:

- ✅ **arch-guard hook** feeds rule violations back as `additionalContext` → agent self-corrects (`.claude/hooks/arch-guard-hook.sh`; verified end-to-end).
- 🚧 **Stop hook** runs the no-dependency fast tests (seconds: backend unit + frontend component) → agent fixes until green. Heavier tiers go to central regression (see Test tiers below).
- 🚧 **Adversarial review subagent** — checks the diff in an independent context (incl. "does the diff contradict design.md?").
- 🚧 **Frontend Playwright** interaction tests assert behavior; humans only judge look / feel / UX.
- ✅ **Circuit breaker** — any hook can be disabled fast (env flag / settings comment) if it misfires.

**Test tiers** (the split is "external dependency or not"):
- **Path-specific PR checks:** CI already configures [frontend quality checks](../.github/workflows/frontend-quality.yml) and [tenant context regression checks](../.github/workflows/tenant-context-quality.yml) for their respective paths.
- **Self-check gate:** [self-check quality checks](../.github/workflows/selfcheck-quality.yml) validate the checklist, run the self-check tests and list the items a change may affect. They run on every pull request and on direct pushes to `feat/**`. A direct push is only reported, not blocked.
- **Backend regression:** [backend regression](../.github/workflows/backend-regression.yml) runs `test/memory`, `test/workflow` and `test/open_api` on every pull request. When a change makes one of these tests stale, update the test in the same pull request. CI does not run the other backend test directories, except the cases named in the tenant context and self-check workflows.
- **Self-check after a merge into `release`:** the Drone pipeline `release_selfcheck` runs the required items on the test environment after the deployment. It reports and does not block yet.
- **Unified fast PR gate** (planned, no external dependencies): backend unit tests, frontend component tests, Ruff, and the architecture guard. 🚧
- **Central regression** (pre-release / periodic, needs full env): DM8 full + middleware integration + API e2e + Playwright. → **not in per-feature gates by design** (constitution C2). 🚧

---

## 7. Doc-drift prevention (incl. hotfix path) 🚧

Biggest drift risk: **hotfixes that skip SDD** — code changes, nobody updates design. Planned mitigation:
- A change hitting a file/symbol covered by a design decision/contract/gotcha → review subagent flags "diff vs design mismatch".
- A hotfix that reveals the original design was wrong → update the design decision **and add a known-gotcha** ("why the old approach fails"). Highest-value gotcha source — learned by getting burned.

---

## 8. Status & Roadmap

**✅ Live now:**
- Doc layering: `constitution.md`, slimmed root + per-subproject `AGENTS.md`, this guide, `docs/architecture/` ownership.
- **All three feature templates on the new model**: spec = What-only, P0/complex AC in EARS form (small features use table form); design = decisions+gotchas referencing constitution + deviation tiering; tasks = wave organization + one-line deviation log.
- arch-guard hook feeding violations back to the agent (verified end-to-end).
- Track selection (§1); three fixed pause points (§3); circuit breaker; `/sdd-review` · `/task-review` · `/e2e-test`.
- The design review checklist includes the Constitution Check (§5).

**🚧 Planned (not active — do not assume):**
- `/sdd-review spec` does not yet enforce EARS on P0 specs (convention only for now).
- Stop hook self-fix; adversarial review subagent; Playwright frontend tests; CI auto-review; doc-drift subagent (§6, §7).
- The unified fast PR gate and central regression environment are planned (§6).
- Deviation re-confirm / drift enforcement is tooling-only-planned — templates already prompt it, nothing enforces it yet.

**Open decisions:**
- ~~EARS enforcement scope~~ — **decided: EARS for P0/complex features, table form for small ones.**
- tasks dependency format (markdown waves vs JSON) — leaning markdown.
- Visual-regression testing — deferred.

> Each 🚧 item should land with a minimal eval (does it actually reduce human intervention?) before being treated as ✅ — see §0 lesson.

## 9. Writing & branching rules

Moved out of root `AGENTS.md §6`; root keeps a one-line summary of the release-line rule.

- **Renumbering a section means running a cross-reference sweep** — collect every `§X.Y` reference and every heading, and diff both ways. Prose problems are caught by reading the document once; broken references are not.
- **Write AC ids out in full** (`AC-P4、AC-P5`, never `AC-P4 / P5`): a contracted form is not greppable and breaks the traceability chain. Anything meant to change later belongs in an AC, not a comment — comments get lost, ACs get checked at delivery.
- **Whether a feature actually shipped cannot be read off the `features/` directory**, nor off its entry in the release contract: complete spec and design documents with zero lines of implementation have happened. Grep the implementation side for real wiring (registration, call sites, i18n keys) before claiming delivery.
- **The release-line branch is the single source of truth.** Anything not specific to a derived branch lands on the current release line first, and derived branches merge down from it. Doing it the other way round — first on the derived branch, then cherry-picked back — leaves the same change on two lines under different hashes, so history carries it twice and "did this reach the release line?" can only be answered by comparing content. Across version lines, cherry-pick only, and only from a commit that is already on a release line. When back-porting, `git cherry` is not a reliable duplicate check: a fix that was picked into a hotfix branch and then merged forward is an *ancestor* of the merge base, so the comparison range is empty and it looks absent. Check per file with `git diff <base> <head> -- <file>` plus `git log <base> -- <file>`, and record any deliberate divergence from the source branch — otherwise the next person "corrects" it back.
