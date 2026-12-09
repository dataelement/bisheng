import type { ProbeResult, RunProgress } from "@/controllers/API/selfcheck"

/**
 * Network-entry checks the admin's browser runs while the progress page is open
 * (design decision 6, AC-23, AC-47). The backend sits behind the entrance nginx
 * and WAF, so only the browser sees the path a real user takes.
 */

export type ProbeKey = "download" | "clientPage" | "websocket" | "configApi"

/** Which probe answers each browser item of the checklist. Unknown ids are left alone. */
export const ITEM_PROBES: Record<string, ProbeKey> = {
    "WS-005": "download",
    "INF-042": "clientPage",
    "INF-043": "websocket",
    "WS-002": "websocket",
    "INF-028": "configApi",
}

export interface BrowserCheckDeps {
    probes: {
        download: (url: string, size: number) => Promise<ProbeResult>
        clientPage: () => Promise<ProbeResult>
        websocket: () => Promise<ProbeResult>
        configApi: () => Promise<ProbeResult>
    }
    post: (runId: number, itemId: string, result: ProbeResult) => Promise<unknown>
}

/**
 * One runner per opened progress page. `sync` is called with every poll result:
 * it starts the checks that have no result yet, once each, and retries an item
 * whose post failed on the next poll. The download waits until the worker has
 * uploaded its object (`object_url` is null until then).
 */
export function createBrowserCheckRunner(deps: BrowserCheckDeps) {
    const started = new Set<string>()
    // Several items share one probe (both WebSocket items); run it once.
    const probeRuns = new Map<ProbeKey, Promise<ProbeResult>>()

    const runProbe = (key: ProbeKey, run: RunProgress): Promise<ProbeResult> => {
        let pending = probeRuns.get(key)
        if (!pending) {
            const { object_url, object_size } = run.browser_probe
            pending = key === "download" ? deps.probes.download(object_url as string, object_size) : deps.probes[key]()
            probeRuns.set(key, pending)
        }
        return pending
    }

    const sync = (run: RunProgress): Promise<void>[] => {
        if (run.status !== "running") return []
        const tasks: Promise<void>[] = []
        for (const item of run.browser_items) {
            const key = ITEM_PROBES[item.id]
            if (item.done || !key || started.has(item.id)) continue
            if (key === "download" && !run.browser_probe.object_url) continue
            started.add(item.id)
            tasks.push(
                runProbe(key, run)
                    .then((result) => deps.post(run.id, item.id, result))
                    .then(() => undefined)
                    .catch(() => {
                        // Post failed (network blip): try again on the next poll.
                        started.delete(item.id)
                    }),
            )
        }
        return tasks
    }

    return { sync }
}
