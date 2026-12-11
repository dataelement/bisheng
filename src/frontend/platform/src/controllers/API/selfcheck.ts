import axios from "@/controllers/request"

/** System self-check API (F001). Every endpoint is for the global super admin only. */

export type GroupState = "on" | "off" | "needs_judgement"
export type ItemStatus = "pass" | "fail" | "ops" | "skip" | "disabled" | "unchecked" | "not_run"
export type ProgressStatus = ItemStatus | "running" | "pending"
export type RunStatus = "running" | "succeeded" | "failed" | "cancelled" | "interrupted"

export interface CheckItemBase {
    id: string
    name: string
    domain: string
    level: string
    group: string | null
}

export interface CheckMembers {
    item_count: number
    est_seconds: number
    items: CheckItemBase[]
}

export interface CheckGroup extends CheckMembers {
    key: string
    name: string
    intro: string
    state: GroupState
    basis: string | null
}

export interface CheckGroups {
    required: CheckMembers
    groups: CheckGroup[]
}

export interface RunHeader {
    id: number
    run_no: string
    status: RunStatus
    scope: { required: boolean; groups: { key: string; name: string }[] }
    started_by: { user_id: number; user_name: string }
    create_time: string
    finish_time: string | null
}

export type ResultCounts = Record<ItemStatus, number>

export interface RunListItem extends RunHeader {
    counts: ResultCounts | null
}

export interface ProgressItem extends CheckItemBase {
    status: ProgressStatus
    reason: string | null
}

export interface RunProgress extends RunHeader {
    total: number
    done: number
    running: CheckItemBase[]
    items: ProgressItem[]
    problems: (ProgressItem & { fix_hint: string | null })[]
    browser_items: (CheckItemBase & { done: boolean })[]
    browser_probe: { object_url: string | null; object_size: number }
}

export interface ReportItem extends CheckItemBase {
    status: ItemStatus
    duration_ms: number | null
    reason: string | null
    failed_step: string | null
    /** Signed link to the masked failure screenshot of a page check; null otherwise. */
    screenshot_url?: string | null
    fix_hint: string | null
    ops_key: string | null
    needs_ops: boolean
    cases: string[]
}

export interface RunReport {
    run: RunHeader
    counts: ResultCounts
    failures: ReportItem[]
    domains: { domain: string; items: ReportItem[] }[]
    manual_checks: (CheckItemBase & { fix_hint: string | null })[]
    ops_text: string
    retained: { kind: string; ref: string; reason: string }[]
    error: string | null
}

const BASE = "/api/v1/selfcheck"

export async function getCheckGroupsApi(): Promise<CheckGroups> {
    return await axios.get(`${BASE}/groups`)
}

export async function listRunsApi(silent = false): Promise<RunListItem[]> {
    return await axios.get(`${BASE}/runs`, { silent })
}

/** Rejects with status_code 28201 and data.run_id when a run is already in progress (AC-19). */
export async function startRunApi(groups: string[]): Promise<{ run_id: number; run_no: string; status: RunStatus }> {
    return await axios.post(`${BASE}/runs`, { groups }, { silent: true })
}

export async function getRunApi(runId: number, silent = false): Promise<RunProgress> {
    return await axios.get(`${BASE}/runs/${runId}`, { silent })
}

export async function getRunReportApi(runId: number): Promise<RunReport> {
    return await axios.get(`${BASE}/runs/${runId}/report`)
}

export async function cancelRunApi(runId: number): Promise<{ run_id: number; status: RunStatus }> {
    return await axios.post(`${BASE}/runs/${runId}/cancel`)
}

/** `accepted` is false once the run has ended or the item already has a result. */
export async function postBrowserResultApi(
    runId: number,
    body: { item_id: string; status: "pass" | "fail"; reason?: string },
): Promise<{ accepted: boolean }> {
    return await axios.post(`${BASE}/runs/${runId}/browser-results`, body, { silent: true })
}

// ---- Browser network-entry probes (design decision 6) ----------------------
// These use fetch / WebSocket on purpose: the axios wrapper redirects a GET 403
// to the 403 page, while here a 403 from the customer's WAF is the finding.

export interface ProbeResult {
    ok: boolean
    /** What the browser saw, for the reason line when the check fails. */
    detail?: string
    /** A more specific reason key under `browserReason`, used instead of the item's own key. */
    reason?: string
}

const PROBE_TIMEOUT_MS = 15000

function appPath(path: string) {
    return `${__APP_ENV__.BASE_URL || ""}${path}`
}

async function probeFetch(url: string): Promise<Response> {
    return await fetch(url, { credentials: "include", cache: "no-store", signal: AbortSignal.timeout(PROBE_TIMEOUT_MS) })
}

function describeError(error: unknown): string {
    return error instanceof Error ? `${error.name}: ${error.message}` : String(error)
}

/** WS-005: download the signed object link and compare its size. */
export async function probeDownload(url: string, expectedSize: number): Promise<ProbeResult> {
    try {
        const response = await probeFetch(url)
        if (!response.ok) return { ok: false, detail: `HTTP ${response.status}` }
        const size = (await response.blob()).size
        if (size === expectedSize) return { ok: true }
        // nginx without the /object/ route falls back to the app's index.html.
        if (response.headers.get("content-type")?.includes("text/html")) return { ok: false, reason: "downloadHtml" }
        return { ok: false, reason: "downloadSize", detail: `${size} / ${expectedSize}` }
    } catch (error) {
        return { ok: false, detail: describeError(error) }
    }
}

/** INF-042: one static file of the user-facing app. */
export async function probeClientPage(): Promise<ProbeResult> {
    try {
        const response = await probeFetch(appPath("/workspace/robots.txt"))
        return response.ok ? { ok: true } : { ok: false, detail: `HTTP ${response.status}` }
    } catch (error) {
        return { ok: false, detail: describeError(error) }
    }
}

/** INF-028: a frozen legacy API whose path contains "config"; a WAF block page is not JSON. */
export async function probeConfigApi(): Promise<ProbeResult> {
    try {
        const response = await probeFetch(appPath("/api/v1/web/config"))
        if (!response.ok) return { ok: false, detail: `HTTP ${response.status}` }
        const body = await response.json().catch(() => null)
        // A WAF block page is HTML, not the JSON the API returns.
        return body && typeof body === "object" ? { ok: true } : { ok: false, reason: "configApiNotJson" }
    } catch (error) {
        return { ok: false, detail: describeError(error) }
    }
}

/** INF-043 / WS-002: open the ws-ping socket under one prefix and wait for {"type":"pong"}. */
export function probeWebSocket(prefix: "/api" | "/workspace/api"): Promise<ProbeResult> {
    const protocol = window.location.protocol === "https:" ? "wss" : "ws"
    const url = `${protocol}://${window.location.host}${appPath(`${prefix}/v1/selfcheck/ws-ping`)}`
    return new Promise((resolve) => {
        let settled = false
        let ws: WebSocket
        const finish = (result: ProbeResult) => {
            if (settled) return
            settled = true
            clearTimeout(timer)
            try { ws.close() } catch { /* already closed */ }
            resolve(result)
        }
        const timer = setTimeout(() => finish({ ok: false, detail: `${prefix}: timeout` }), PROBE_TIMEOUT_MS)
        try {
            ws = new WebSocket(url)
        } catch (error) {
            finish({ ok: false, detail: `${prefix}: ${describeError(error)}` })
            return
        }
        ws.onmessage = (event) => {
            try {
                const ok = JSON.parse(String(event.data))?.type === "pong"
                finish(ok ? { ok: true } : { ok: false, detail: `${prefix}: unexpected message` })
            } catch {
                finish({ ok: false, detail: `${prefix}: unexpected message` })
            }
        }
        ws.onerror = () => finish({ ok: false, detail: `${prefix}: connection error` })
        ws.onclose = (event) => finish({ ok: false, detail: `${prefix}: closed (${event.code})` })
    })
}
