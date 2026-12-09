import { Alert, Button, Tag, cn, toast } from "@bisheng/ui"
import { Outlined } from "bisheng-icons"
import { type ReactNode, useMemo, useState } from "react"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import type { ReportItem, RunListItem, RunReport } from "@/controllers/API/selfcheck"
import { copyText } from "@/utils"
import { HistoryMenu } from "./HistoryMenu"
import { buildReportSections, groupByDomain, sortFailures, type DomainGroup } from "./reportSections"
import { CELL_CLASS, NS, STATUS_TAG, formatTime } from "./shared"

interface ReportViewProps {
    report: RunReport
    runs: RunListItem[]
}

/** Report of one run (AC-32..AC-36, AC-24): failures first and open, the rest folded by result and domain. */
export function ReportView({ report, runs }: ReportViewProps) {
    const { t } = useTranslation(NS)
    const navigate = useNavigate()
    const { run, counts } = report
    const failures = useMemo(() => sortFailures(report.failures), [report.failures])
    const sections = useMemo(() => buildReportSections(report), [report])
    const manual = useMemo(() => groupByDomain(report.manual_checks), [report.manual_checks])
    const total = Object.values(counts).reduce((sum, value) => sum + value, 0)
    const failed = counts.fail + counts.ops
    const skipped = counts.skip + counts.not_run

    const handleCopy = () => {
        Promise.resolve(copyText(report.ops_text)).then(() => toast.show({ type: "success", message: t("report.copied") }))
    }

    const bar = [
        ["pass", counts.pass],
        ["fail", counts.fail],
        ["ops", counts.ops],
        ["skip", skipped],
        ["disabled", counts.disabled + counts.unchecked],
    ] as const

    return (
        <div className="pb-8" data-testid="selfcheck-report">
            <div className="flex flex-wrap items-start gap-4">
                <div className="min-w-0 flex-1">
                    <h1 className="flex items-center gap-2 text-xl font-semibold text-text-1">
                        {failed ? t("report.titleFailed", { count: failed, ops: counts.ops }) : t("report.titlePassed")}
                        {run.status !== "succeeded" && <Tag color="warning">{t(`runStatus.${run.status}`)}</Tag>}
                    </h1>
                    <p className="mt-1 text-sm text-text-3">
                        {t("report.meta", {
                            scope: [t("scope.required"), ...run.scope.groups.map((group) => group.name)].join(t("scope.join")),
                            total,
                            start: formatTime(run.create_time),
                            end: formatTime(run.finish_time),
                            user: run.started_by.user_name || run.started_by.user_id,
                        })}
                    </p>
                    <p className="mt-1 text-sm text-text-2" data-testid="selfcheck-report-counts">
                        {t("report.counts", { pass: counts.pass, fail: failed, skip: skipped, disabled: counts.disabled, unchecked: counts.unchecked })}
                    </p>
                </div>
                <HistoryMenu runs={runs} currentId={run.id} />
                <Button variant="outlined" color="default" disabled={!report.ops_text} onClick={handleCopy} data-testid="selfcheck-copy-ops">
                    {report.ops_text ? t("report.copyOps") : t("report.copyOpsNone")}
                </Button>
                <Button onClick={() => navigate("/system-check")} data-testid="selfcheck-new">
                    {t("report.newCheck")}
                </Button>
            </div>

            {total > 0 && (
                <div className="mt-4 flex h-2 overflow-hidden rounded-full bg-fill-2" aria-hidden>
                    {bar.map(([key, value]) =>
                        value ? <span key={key} className={CELL_CLASS[key]} style={{ width: `${(value / total) * 100}%` }} /> : null,
                    )}
                </div>
            )}

            <div className="mt-4 flex flex-col gap-3">
                {report.error && <Alert type="error" description={t("report.error", { error: report.error })} />}
                <Alert type="info" description={t("report.networkNote")} />
            </div>

            <div className="mt-4 rounded-xl border border-border-base" data-testid="selfcheck-failures">
                {failures.length ? (
                    failures.map((item) => <ItemRow key={item.id} item={item} defaultOpen />)
                ) : (
                    <p className="p-4 text-sm text-text-2">{t("report.allPassedBody", { count: total })}</p>
                )}
            </div>

            <div className="mt-4 rounded-xl border border-border-base">
                {sections.map((section) => (
                    <Section
                        key={section.key}
                        id={section.key}
                        title={t(`report.sections.${section.key}`)}
                        note={t(`report.sections.${section.key}Note`, { defaultValue: "" })}
                        count={section.items}
                    >
                        <DomainList groups={section.groups} render={(item) => <ItemRow key={item.id} item={item} />} />
                    </Section>
                ))}
                {manual.length > 0 && (
                    <Section id="manual" title={t("report.sections.manual")} note={t("report.sections.manualNote")} count={report.manual_checks.length}>
                        <DomainList
                            groups={manual}
                            render={(item) => (
                                <div key={item.id} className="px-4 py-2 text-sm">
                                    <div className="flex gap-2">
                                        <span className="font-mono text-text-3">{item.id}</span>
                                        <span className="text-text-1">{item.name}</span>
                                    </div>
                                    {item.fix_hint && <div className="mt-1 text-text-3">{item.fix_hint}</div>}
                                </div>
                            )}
                        />
                    </Section>
                )}
                {report.retained.length > 0 && (
                    <Section id="retained" title={t("report.sections.retained")} note={t("report.sections.retainedNote")} count={report.retained.length}>
                        {report.retained.map((entry) => (
                            <div key={`${entry.kind}:${entry.ref}`} className="flex gap-4 px-4 py-2 text-sm">
                                <span className="min-w-0 flex-1 break-all text-text-1">{entry.ref}</span>
                                <span className="text-text-3">{entry.reason}</span>
                            </div>
                        ))}
                    </Section>
                )}
            </div>
        </div>
    )
}

function DomainList<T extends { domain: string }>({ groups, render }: { groups: DomainGroup<T>[]; render: (item: T) => ReactNode }) {
    return (
        <>
            {groups.map((group) => (
                <div key={group.domain}>
                    <div className="flex gap-2 bg-fill-1 px-4 py-1.5 text-xs text-text-2">
                        {group.domain}
                        <span className="text-text-3">{group.items.length}</span>
                    </div>
                    {group.items.map(render)}
                </div>
            ))}
        </>
    )
}

interface SectionProps {
    id: string
    title: string
    note: string
    count: number
    children: ReactNode
}

function Section({ id, title, note, count, children }: SectionProps) {
    const [open, setOpen] = useState(false)
    return (
        <section className="border-b border-border-base last:border-b-0">
            <button
                type="button"
                className="flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-fill-1"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
                data-testid={`selfcheck-section-${id}`}
            >
                <Outlined.Right className={cn("size-4 text-text-3 transition-transform", open && "rotate-90")} />
                <span className="font-medium text-text-1">{title}</span>
                <span className="text-sm text-text-3">{count}</span>
                <span className="min-w-0 flex-1 truncate text-sm text-text-3">{note}</span>
            </button>
            {open && <div className="pb-2">{children}</div>}
        </section>
    )
}

function ItemRow({ item, defaultOpen = false }: { item: ReportItem; defaultOpen?: boolean }) {
    const { t } = useTranslation(NS)
    const [open, setOpen] = useState(defaultOpen)
    const details: [string, ReactNode][] = []
    if (item.reason) details.push([t("report.reason"), item.reason])
    if (item.failed_step) details.push([t("report.failedStep"), item.failed_step])
    if (item.screenshot_url)
        details.push([
            t("report.screenshot"),
            <a href={item.screenshot_url} target="_blank" rel="noreferrer" className="text-primary hover:underline">
                {t("report.viewScreenshot")}
            </a>,
        ])
    if (item.fix_hint && item.status !== "pass") details.push([t("report.fixHint"), item.fix_hint])
    if (item.ops_key && item.needs_ops) details.push([t("report.opsKey"), <code className="break-all">{item.ops_key}</code>])
    if (item.cases.length) details.push([t("report.cases"), item.cases.join(" · ")])

    return (
        <div className="border-b border-border-base last:border-b-0" data-testid={`selfcheck-item-${item.id}`}>
            <button
                type="button"
                className="flex w-full items-center gap-3 px-4 py-2.5 text-left text-sm hover:bg-fill-1"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
            >
                <Outlined.Right className={cn("size-4 shrink-0 text-text-3 transition-transform", open && "rotate-90")} />
                <span className="w-20 shrink-0 font-mono text-text-3">{item.id}</span>
                <span className="min-w-0 flex-1 text-text-1">{item.name}</span>
                {item.group && <Tag size="small">{t("report.optional")}</Tag>}
                {item.duration_ms != null && (
                    <span className="text-xs text-text-3">{t("report.durationSec", { value: (item.duration_ms / 1000).toFixed(1) })}</span>
                )}
                <Tag size="small" color={STATUS_TAG[item.status]}>{t(`status.${item.status}`)}</Tag>
            </button>
            {open && details.length > 0 && (
                <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1.5 px-11 pb-3 text-sm">
                    {details.map(([label, value]) => (
                        <div key={label} className="contents">
                            <dt className="text-text-3">{label}</dt>
                            <dd className="whitespace-pre-wrap break-words text-text-1">{value}</dd>
                        </div>
                    ))}
                </dl>
            )}
        </div>
    )
}
