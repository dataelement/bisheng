import type { TFunction } from "i18next"
import { describe, expect, it } from "vitest"

import type { CheckGroup, CheckGroups } from "@/controllers/API/selfcheck"
import { estMinutes, formatClock, scopeLabel, selectionTotal, visibleGroups } from "./shared"

// Echo the key and its options, so the assertions see which copy and values were chosen.
const t = ((key: string, options?: Record<string, unknown>) => {
    const values = Object.fromEntries(Object.entries(options ?? {}).filter(([name]) => name !== "ns"))
    return Object.keys(values).length ? `${key}${JSON.stringify(values)}` : key
}) as unknown as TFunction

const group = (key: string, item_count: number, est_seconds: number): CheckGroup => ({
    key,
    name: key,
    intro: "",
    state: "off",
    basis: null,
    item_count,
    est_seconds,
    items: [],
})

const groups: CheckGroups = {
    required: { item_count: 120, est_seconds: 600, items: [] },
    groups: [group("pro", 10, 90), group("channel", 4, 30), group("desktop", 2, 15)],
}

describe("selectionTotal (AC-16)", () => {
    it("counts the required card alone when nothing is chosen", () => {
        expect(selectionTotal(groups, new Set())).toEqual({ count: 120, seconds: 600 })
    })

    it("adds only the chosen groups and ignores unknown keys", () => {
        expect(selectionTotal(groups, new Set(["pro", "desktop", "gone"]))).toEqual({ count: 132, seconds: 705 })
    })
})

describe("estMinutes", () => {
    it("rounds up and never shows less than one minute", () => {
        expect(estMinutes(0)).toBe(1)
        expect(estMinutes(59)).toBe(1)
        expect(estMinutes(60)).toBe(1)
        expect(estMinutes(61)).toBe(2)
        expect(estMinutes(705)).toBe(12)
    })
})

describe("formatClock", () => {
    it("shows minutes and zero-padded seconds under an hour", () => {
        expect(formatClock(0, t)).toBe('time.minSec{"m":0,"s":"00"}')
        expect(formatClock(65.4, t)).toBe('time.minSec{"m":1,"s":"05"}')
        expect(formatClock(3599, t)).toBe('time.minSec{"m":59,"s":"59"}')
    })

    it("switches to hours and minutes from one hour, and clamps negative values", () => {
        expect(formatClock(3600, t)).toBe('time.hourMin{"h":1,"m":0}')
        expect(formatClock(7380, t)).toBe('time.hourMin{"h":2,"m":3}')
        expect(formatClock(-5, t)).toBe('time.minSec{"m":0,"s":"00"}')
    })
})

describe("scopeLabel (AC-46)", () => {
    it("names the required checks, plus the optional group count when there are any", () => {
        expect(scopeLabel({ required: true, groups: [] }, t)).toBe("scope.required")
        const scope = { required: true, groups: [{ key: "pro", name: "pro" }, { key: "channel", name: "channel" }] }
        expect(scopeLabel(scope, t)).toBe('scope.requiredscope.joinscope.optional{"count":2}')
    })
})

describe("visibleGroups", () => {
    const data = { groups: [{ key: "multi_tenant" }, { key: "commercial" }] }

    it("hides the multi-tenant group on a single-tenant install", () => {
        expect(visibleGroups(data, false).groups.map((group) => group.key)).toEqual(["commercial"])
    })

    it("keeps every group when multi-tenant is on", () => {
        expect(visibleGroups(data, true)).toBe(data)
    })
})
