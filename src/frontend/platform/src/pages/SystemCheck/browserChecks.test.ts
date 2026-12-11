import { describe, expect, it, vi } from "vitest"

import type { RunProgress } from "@/controllers/API/selfcheck"
import { createBrowserCheckRunner } from "./browserChecks"

function run(overrides: Partial<RunProgress> = {}): RunProgress {
    const ids = ["WS-005", "INF-042", "INF-043", "WS-002", "INF-028"]
    return {
        id: 7,
        run_no: "r7",
        status: "running",
        scope: { required: true, groups: [] },
        started_by: { user_id: 1, user_name: "admin" },
        create_time: "2026-12-10T10:00:00",
        finish_time: null,
        total: 5,
        done: 0,
        running: [],
        items: [],
        problems: [],
        browser_items: ids.map((id) => ({ id, name: id, domain: "", level: "required", group: null, done: false })),
        browser_probe: { object_url: null, object_size: 41 },
        ...overrides,
    }
}

function deps() {
    return {
        probes: {
            download: vi.fn().mockResolvedValue({ ok: true }),
            clientPage: vi.fn().mockResolvedValue({ ok: true }),
            websocket: vi.fn().mockResolvedValue({ ok: false, detail: "/api: timeout" }),
            configApi: vi.fn().mockResolvedValue({ ok: false, detail: "HTTP 403" }),
        },
        post: vi.fn().mockResolvedValue({ accepted: true }),
    }
}

describe("browser check runner", () => {
    it("runs every missing item once and shares the WebSocket probe", async () => {
        const d = deps()
        const runner = createBrowserCheckRunner(d)
        await Promise.all(runner.sync(run()))

        // The download waits for the object link.
        expect(d.probes.download).not.toHaveBeenCalled()
        expect(d.probes.websocket).toHaveBeenCalledTimes(1)
        expect(d.post.mock.calls.map((c) => c[1]).sort()).toEqual(["INF-028", "INF-042", "INF-043", "WS-002"])
        expect(d.post).toHaveBeenCalledWith(7, "INF-028", { ok: false, detail: "HTTP 403" })

        // Next poll: the link is there, the others are not repeated.
        await Promise.all(runner.sync(run({ browser_probe: { object_url: "/bisheng/x?sig=1", object_size: 41 } })))
        expect(d.probes.download).toHaveBeenCalledWith("/bisheng/x?sig=1", 41)
        expect(d.post).toHaveBeenCalledTimes(5)
    })

    it("skips items that already have a result, e.g. when the page is reopened (AC-47)", async () => {
        const d = deps()
        const progress = run()
        progress.browser_items = progress.browser_items.map((item) => ({ ...item, done: item.id !== "INF-042" }))
        await Promise.all(createBrowserCheckRunner(d).sync(progress))
        expect(d.post).toHaveBeenCalledTimes(1)
        expect(d.post).toHaveBeenCalledWith(7, "INF-042", { ok: true })
    })

    it("does nothing once the run has ended", () => {
        const d = deps()
        expect(createBrowserCheckRunner(d).sync(run({ status: "succeeded" }))).toEqual([])
        expect(d.probes.clientPage).not.toHaveBeenCalled()
    })

    it("retries an item on the next poll when posting its result failed", async () => {
        const d = deps()
        d.post.mockRejectedValueOnce(new Error("network"))
        const runner = createBrowserCheckRunner(d)
        const only = run()
        only.browser_items = only.browser_items.filter((item) => item.id === "INF-042")
        await Promise.all(runner.sync(only))
        await Promise.all(runner.sync(only))
        expect(d.post).toHaveBeenCalledTimes(2)
        // The probe itself is not repeated, only the post.
        expect(d.probes.clientPage).toHaveBeenCalledTimes(1)
    })
})
