import { Button, type TagColor } from "@bisheng/ui"
import type { TFunction } from "i18next"
import { useTranslation } from "react-i18next"

import { LoadingState } from "@/components/bs-icons/loading/LoadingState"
import type { CheckGroups, ProgressStatus, RunHeader } from "@/controllers/API/selfcheck"
import { formatDate } from "@/util/utils"

export const NS = "selfcheck"

/** Row look shared by the scope table and the setup steps, so both tabs read as one page. */
export const LIST_FRAME = "rounded-xl border border-border-base"
export const ROW_HEIGHT = "h-12"
export const ROW_TONE = ["bg-bg-page", "bg-fill-1/60"] as const

export const STATUS_TAG: Record<ProgressStatus, TagColor> = {
    pass: "success",
    fail: "danger",
    ops: "warning",
    skip: "default",
    not_run: "default",
    disabled: "default",
    unchecked: "default",
    running: "brand",
    pending: "default",
}

/** Indicator cell fill per status; the legend uses the same classes. */
export const CELL_CLASS: Record<ProgressStatus, string> = {
    pass: "bg-success",
    fail: "bg-danger",
    ops: "bg-warning",
    skip: "bg-fill-4",
    not_run: "bg-fill-4",
    disabled: "border border-fill-4 bg-transparent",
    unchecked: "border border-fill-4 bg-transparent",
    running: "bg-blue-500 animate-pulse",
    pending: "bg-fill-2",
}

export function formatClock(seconds: number, t: TFunction): string {
    const total = Math.max(0, Math.round(seconds))
    const minutes = Math.floor(total / 60)
    if (minutes >= 60) return t("time.hourMin", { ns: NS, h: Math.floor(minutes / 60), m: minutes % 60 })
    return t("time.minSec", { ns: NS, m: minutes, s: String(total % 60).padStart(2, "0") })
}

/** Items and estimated seconds of a run: the required card plus the chosen optional groups (AC-16). */
export function selectionTotal(groups: CheckGroups, selected: ReadonlySet<string>): { count: number; seconds: number } {
    const chosen = groups.groups.filter((group) => selected.has(group.key))
    return {
        count: groups.required.item_count + chosen.reduce((sum, group) => sum + group.item_count, 0),
        seconds: groups.required.est_seconds + chosen.reduce((sum, group) => sum + group.est_seconds, 0),
    }
}

export function estMinutes(seconds: number): number {
    return Math.max(1, Math.ceil(seconds / 60))
}

export function formatTime(iso: string | null): string {
    if (!iso) return "-"
    const date = new Date(iso)
    return Number.isNaN(date.getTime()) ? iso : formatDate(date, "MM-dd HH:mm")
}

/** "必备检查 + 可选 2 组": what the run covered, without naming how items are checked (AC-46). */
export function scopeLabel(scope: RunHeader["scope"], t: TFunction): string {
    const parts = [t("scope.required", { ns: NS })]
    if (scope.groups.length) parts.push(t("scope.optional", { ns: NS, count: scope.groups.length }))
    return parts.join(t("scope.join", { ns: NS }))
}

export function runPath(runId: number): string {
    return `/system-check?run=${runId}`
}

/** Single-tenant installs never show the 「多租户」 group: tenant wording stays hidden where the switch is known. */
export function visibleGroups<T extends { groups: { key: string }[] }>(data: T, multiTenantEnabled: boolean): T {
    if (multiTenantEnabled) return data
    return { ...data, groups: data.groups.filter((group) => group.key !== "multi_tenant") }
}

export function Loading() {
    return (
        <div className="flex h-full items-center justify-center">
            <LoadingState size="page" />
        </div>
    )
}

export function LoadFailed({ onRetry }: { onRetry: () => void }) {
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
