import { Button, Tooltip, TooltipProvider, cn, toast } from "@bisheng/ui"
import { useEffect, useMemo, useRef, useState } from "react"
import { useTranslation } from "react-i18next"

import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm"
import { showApiError } from "@/controllers/request"
import {
    type ProbeResult,
    type RunProgress,
    cancelRunApi,
    postBrowserResultApi,
    probeClientPage,
    probeConfigApi,
    probeDownload,
    probeWebSocket,
} from "@/controllers/API/selfcheck"
import { ITEM_PROBES, createBrowserCheckRunner } from "./browserChecks"
import { groupByDomain } from "./reportSections"
import { CELL_CLASS, NS, formatClock, scopeLabel } from "./shared"

const LEGEND = ["pass", "fail", "ops", "skip", "disabled", "pending"] as const

/** Both prefixes must upgrade to WebSocket; the first failure is the one reported. */
async function probeBothWebSockets(): Promise<ProbeResult> {
    const results = await Promise.all([probeWebSocket("/api"), probeWebSocket("/workspace/api")])
    return results.find((result) => !result.ok) ?? { ok: true }
}

/**
 * Runs the browser checks for this page (AC-23, AC-47). One runner per mount, so
 * reopening the page during a run redoes only the items that have no result yet.
 */
function useBrowserChecks(progress: RunProgress) {
    const { t } = useTranslation(NS)
    const runner = useRef<ReturnType<typeof createBrowserCheckRunner>>()
    if (!runner.current) {
        runner.current = createBrowserCheckRunner({
            probes: {
                download: probeDownload,
                clientPage: probeClientPage,
                websocket: probeBothWebSockets,
                configApi: probeConfigApi,
            },
            post: (runId, itemId, result) =>
                postBrowserResultApi(runId, {
                    item_id: itemId,
                    status: result.ok ? "pass" : "fail",
                    reason: result.ok ? undefined : t(`browserReason.${result.reason ?? ITEM_PROBES[itemId]}`, { detail: result.detail ?? "" }),
                }),
        })
    }
    useEffect(() => {
        runner.current?.sync(progress)
    }, [progress])
}

function useElapsedSeconds(since: string) {
    const [now, setNow] = useState(() => Date.now())
    useEffect(() => {
        const timer = setInterval(() => setNow(Date.now()), 1000)
        return () => clearInterval(timer)
    }, [])
    return (now - new Date(since).getTime()) / 1000
}

interface ProgressViewProps {
    progress: RunProgress
}

/** Progress of a running check (AC-17): total count, current items, the indicator matrix and the problems so far. */
export function ProgressView({ progress }: ProgressViewProps) {
    const { t } = useTranslation(NS)
    useBrowserChecks(progress)
    const elapsed = useElapsedSeconds(progress.create_time)
    const domains = useMemo(() => groupByDomain(progress.items), [progress.items])
    const runningIds = new Set(progress.running.map((item) => item.id))
    const browserPending = progress.browser_items.some((item) => !item.done)
    const percent = progress.total ? Math.round((progress.done / progress.total) * 100) : 0

    const handleCancel = () => {
        bsConfirm({
            title: t("progress.cancelTitle"),
            desc: t("progress.cancelDesc"),
            okTxt: t("progress.cancel"),
            onOk(next) {
                return cancelRunApi(progress.id)
                    .then(() => toast.show({ type: "info", message: t("progress.cancelRequested") }))
                    .catch(showApiError)
                    .finally(next)
            },
        })
    }

    const current = progress.running.length
        ? t("progress.current", { names: progress.running.map((item) => item.name).join(" · ") })
        : browserPending
            ? t("progress.waitingBrowser")
            : t("progress.preparing")

    return (
        <div>
            <div className="flex items-start gap-4">
                <div className="flex-1">
                    <h1 className="text-xl font-semibold text-text-1">
                        {t("progress.title", { scope: scopeLabel(progress.scope, t) })}
                    </h1>
                    <p className="mt-1 max-w-4xl text-sm text-text-3">{t("progress.intro")}</p>
                </div>
                <Button variant="outlined" color="default" onClick={handleCancel} data-testid="selfcheck-cancel">
                    {t("progress.cancel")}
                </Button>
            </div>

            <div className="mt-6 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
                <section className="rounded-xl border border-border-base p-5" data-testid="selfcheck-progress">
                    <div className="flex items-baseline justify-between gap-4">
                        <div>
                            <span className="text-4xl font-semibold text-text-1" data-testid="selfcheck-progress-done">{progress.done}</span>
                            <span className="ml-1 text-text-3">{t("progress.total", { count: progress.total })}</span>
                        </div>
                        <span className="text-sm text-text-3">{t("progress.elapsed", { time: formatClock(elapsed, t) })}</span>
                    </div>
                    <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-fill-2">
                        <div className="h-full rounded-full bg-blue-500 transition-[width]" style={{ width: `${percent}%` }} />
                    </div>
                    <div className="mt-4 flex items-center gap-2 text-sm text-text-2">
                        {progress.running.length > 0 && <span className="size-2 shrink-0 animate-pulse rounded-full bg-blue-500" />}
                        <span className="truncate">{current}</span>
                    </div>

                    <TooltipProvider>
                        <div className="mt-5 grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-3">
                            {domains.map(({ domain, items }) => (
                                <div key={domain} className="contents">
                                    <span className="text-sm text-text-2">{domain}</span>
                                    <div className="flex flex-wrap gap-1">
                                        {items.map((item) => {
                                            const status = runningIds.has(item.id) ? "running" : item.status
                                            return (
                                                <Tooltip key={item.id} content={`${item.id} ${item.name} · ${t(`status.${status}`)}`}>
                                                    <span
                                                        role="img"
                                                        aria-label={`${item.id} ${item.name} ${t(`status.${status}`)}`}
                                                        className={cn("size-3.5 rounded-sm", CELL_CLASS[status])}
                                                    />
                                                </Tooltip>
                                            )
                                        })}
                                    </div>
                                    <span className="text-xs text-text-3">
                                        {`${items.filter((item) => item.status !== "pending" && item.status !== "running").length}/${items.length}`}
                                    </span>
                                </div>
                            ))}
                        </div>
                    </TooltipProvider>
                    <div className="mt-5 flex flex-wrap gap-4 text-xs text-text-3">
                        {LEGEND.map((key) => (
                            <span key={key} className="flex items-center gap-1.5">
                                <span className={cn("size-2.5 rounded-sm", CELL_CLASS[key])} />
                                {t(`legend.${key}`)}
                            </span>
                        ))}
                    </div>
                </section>

                <aside className="rounded-xl border border-border-base p-5" data-testid="selfcheck-problems">
                    <h3 className="flex items-center gap-2 font-medium text-text-1">
                        {t("progress.problems")}
                        {progress.problems.length > 0 && (
                            <span className="rounded-full bg-danger-tint px-2 text-xs text-danger">{progress.problems.length}</span>
                        )}
                    </h3>
                    {progress.problems.length ? (
                        <ul className="mt-3 flex flex-col gap-3">
                            {progress.problems.map((item) => (
                                <li key={item.id} className="flex gap-2">
                                    <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", CELL_CLASS[item.status])} />
                                    <div className="min-w-0">
                                        <div className="text-sm text-text-1">{item.name}</div>
                                        {item.reason && <div className="break-words text-xs text-text-3">{item.reason}</div>}
                                    </div>
                                </li>
                            ))}
                        </ul>
                    ) : (
                        <p className="mt-3 text-sm text-text-3">{t("progress.noProblems")}</p>
                    )}
                </aside>
            </div>
        </div>
    )
}
