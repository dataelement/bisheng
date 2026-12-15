import { describe, expect, it } from "vitest"

import type { ItemStatus, ReportItem, RunReport } from "@/controllers/API/selfcheck"
import { buildReportSections, groupByDomain, sortFailures } from "./reportSections"

const item = (id: string, status: ItemStatus, domain: string, group: string | null = null): ReportItem => ({
    id,
    name: id,
    domain,
    level: group ? "optional" : "required",
    group,
    status,
    duration_ms: 10,
    reason: null,
    failed_step: null,
    fix_hint: null,
    ops_key: null,
    needs_ops: status === "ops",
    cases: [],
})

function report(items: ReportItem[]): RunReport {
    return {
        run: {
            id: 1,
            run_no: "r1",
            status: "succeeded",
            scope: { required: true, groups: [] },
            started_by: { user_id: 1, user_name: "admin" },
            create_time: "2026-12-10T10:00:00",
            finish_time: "2026-12-10T10:20:00",
        },
        counts: { pass: 0, fail: 0, ops: 0, skip: 0, disabled: 0, unchecked: 0, not_run: 0 },
        failures: [],
        domains: groupByDomain(items),
        manual_checks: [],
        ops_text: "",
        retained: [],
        error: null,
    }
}

describe("report sections", () => {
    it("splits by result and groups by domain, browser items inside their own domain", () => {
        const sections = buildReportSections(
            report([
                item("INF-001", "pass", "infra"),
                item("KB-001", "pass", "kb"),
                item("INF-042", "unchecked", "infra"),
                item("WS-005", "pass", "workbench"),
                item("KB-002", "skip", "kb"),
                item("KB-003", "not_run", "kb"),
                item("MDL-009", "disabled", "model", "optional_models"),
            ]),
        )
        expect(sections.map((s) => [s.key, s.items])).toEqual([
            ["skip", 2],
            ["unchecked", 1],
            ["disabled", 1],
            ["pass", 3],
        ])
        expect(sections[3].groups.map((g) => [g.domain, g.items.map((i) => i.id)])).toEqual([
            ["infra", ["INF-001"]],
            ["kb", ["KB-001"]],
            ["workbench", ["WS-005"]],
        ])
        expect(sections[1].groups[0]).toMatchObject({ domain: "infra", items: [{ id: "INF-042" }] })
    })

    it("omits empty sections", () => {
        expect(buildReportSections(report([item("INF-001", "pass", "infra")])).map((s) => s.key)).toEqual(["pass"])
    })

    it("puts failed required checks first, plain failures before ops ones (AC-33)", () => {
        const sorted = sortFailures([
            item("A", "fail", "x", "pro"),
            item("B", "ops", "x"),
            item("C", "ops", "x", "pro"),
            item("D", "fail", "x"),
        ])
        expect(sorted.map((i) => i.id)).toEqual(["D", "B", "A", "C"])
    })
})
