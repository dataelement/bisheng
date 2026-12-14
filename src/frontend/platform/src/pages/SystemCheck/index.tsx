import { Button } from "@bisheng/ui"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useContext, useEffect } from "react"
import { useTranslation } from "react-i18next"
import { Navigate, useSearchParams } from "react-router-dom"

import { LoadingIcon } from "@/components/bs-icons/loading"
import { locationContext } from "@/contexts/locationContext"
import { userContext } from "@/contexts/userContext"
import { getCheckGroupsApi, getRunApi, getRunReportApi, listRunsApi } from "@/controllers/API/selfcheck"
import { PickView } from "./PickView"
import { ProgressView } from "./ProgressView"
import { ReportView } from "./ReportView"
import { NS, runPath, visibleGroups } from "./shared"

export const POLL_MS = 3000

/**
 * System self-check page (F001 T026). `/system-check` picks the scope;
 * `/system-check?run=<id>` shows the run's progress while it runs and its report after.
 * The in-app finish message links to the latter (REPORT_PATH in run_service.py).
 */
export default function SystemCheckPage() {
    const { user } = useContext(userContext)
    // AC-04: only the global super admin; the backend rejects everyone else with 28202.
    if (!user?.is_global_super) return <Navigate to="/403" replace />
    return (
        <div className="h-full overflow-y-auto px-6 pt-6">
            <SystemCheckContent />
        </div>
    )
}

function SystemCheckContent() {
    const [params] = useSearchParams()
    const runId = Number(params.get("run")) || null
    // cacheTime 0: a cached list could still show a finished run as running and redirect to it.
    const runs = useQuery(["selfcheck", "runs", runId], () => listRunsApi(), { cacheTime: 0 })
    return runId ? <RunContent runId={runId} runs={runs.data ?? []} /> : <PickContent runs={runs.data} />
}

function PickContent({ runs }: { runs?: Awaited<ReturnType<typeof listRunsApi>> }) {
    const { appConfig } = useContext(locationContext)
    const groups = useQuery(["selfcheck", "groups"], getCheckGroupsApi, { enabled: !!runs })
    const active = runs?.find((run) => run.status === "running")
    // A run in progress owns the page: open it instead of offering a second start.
    if (active) return <Navigate to={runPath(active.id)} replace />
    if (groups.isError) return <LoadFailed onRetry={() => groups.refetch()} />
    if (!runs || !groups.data) return <Loading />
    return <PickView groups={visibleGroups(groups.data, appConfig.multiTenantEnabled)} runs={runs} />
}

function RunContent({ runId, runs }: { runId: number; runs: Awaited<ReturnType<typeof listRunsApi>> }) {
    const progress = useQuery(["selfcheck", "run", runId], () => getRunApi(runId, true), {
        // Poll while the run is going (AC-17); stop once it has ended.
        refetchInterval: (data) => (data?.status === "running" ? POLL_MS : false),
        refetchIntervalInBackground: true,
    })
    const finished = !!progress.data && progress.data.status !== "running"
    const report = useQuery(["selfcheck", "report", runId], () => getRunReportApi(runId), { enabled: finished })
    const queryClient = useQueryClient()
    // The history list was read while this run was still going.
    useEffect(() => {
        if (finished) queryClient.invalidateQueries(["selfcheck", "runs"])
    }, [finished, queryClient])

    if (progress.isError && !progress.data) return <LoadFailed onRetry={() => progress.refetch()} />
    if (!progress.data) return <Loading />
    if (!finished) return <ProgressView progress={progress.data} />
    if (report.isError) return <LoadFailed onRetry={() => report.refetch()} />
    if (!report.data) return <Loading />
    return <ReportView report={report.data} runs={runs} />
}

function Loading() {
    return (
        <div className="flex h-64 items-center justify-center">
            <LoadingIcon />
        </div>
    )
}

function LoadFailed({ onRetry }: { onRetry: () => void }) {
    const { t } = useTranslation(NS)
    return (
        <div className="flex h-64 flex-col items-center justify-center gap-3 text-sm text-text-3">
            {t("loadFailed")}
            <Button variant="outlined" color="default" onClick={onRetry}>
                {t("retry")}
            </Button>
        </div>
    )
}
