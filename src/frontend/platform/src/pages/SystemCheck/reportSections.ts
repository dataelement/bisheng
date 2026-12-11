import type { ItemStatus, ReportItem, RunReport } from "@/controllers/API/selfcheck"

/**
 * Collapsible report sections below the failures (AC-33, AC-35): one section per
 * result, items grouped by functional domain inside each. Browser checks carry
 * their own domain, so they land in that domain like any other item.
 */

export type SectionKey = "skip" | "unchecked" | "disabled" | "pass"

export interface DomainGroup<T> {
    domain: string
    items: T[]
}

export interface ReportSection {
    key: SectionKey
    items: number
    groups: DomainGroup<ReportItem>[]
}

/** Section order follows the prototype: what blocked a check first, what passed last. */
const SECTION_OF: Partial<Record<ItemStatus, SectionKey>> = {
    skip: "skip",
    not_run: "skip",
    unchecked: "unchecked",
    disabled: "disabled",
    pass: "pass",
}
const SECTION_ORDER: SectionKey[] = ["skip", "unchecked", "disabled", "pass"]

export function groupByDomain<T extends { domain: string }>(items: T[]): DomainGroup<T>[] {
    const groups = new Map<string, T[]>()
    for (const item of items) {
        const list = groups.get(item.domain)
        if (list) list.push(item)
        else groups.set(item.domain, [item])
    }
    return [...groups].map(([domain, list]) => ({ domain, items: list }))
}

export function buildReportSections(report: RunReport): ReportSection[] {
    const all = report.domains.flatMap((group) => group.items)
    return SECTION_ORDER.map((key) => {
        const items = all.filter((item) => SECTION_OF[item.status] === key)
        return { key, items: items.length, groups: groupByDomain(items) }
    }).filter((section) => section.items > 0)
}

/** Failed required checks first (AC-33), then the optional ones; plain failures before ops ones. */
export function sortFailures(failures: ReportItem[]): ReportItem[] {
    // Required checks have no optional group.
    const rank = (item: ReportItem) => (item.group == null ? 0 : 2) + (item.status === "fail" ? 0 : 1)
    return [...failures].sort((a, b) => rank(a) - rank(b))
}
