import './usage-analysis.css'
import './usage-analysis-details.css'
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useQueries, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Button, Segmented, Select } from '@bisheng/ui'
import { LoadingState } from '@/components/bs-icons/loading/LoadingState'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/bs-ui/popover'
import { useSelectLabels } from '@/components/bs-comp/formFields/useSelectLabels'
import { getDepartmentChildrenApi } from '@/controllers/API/department'
import {
    getDshUsageAnalytics, usageMetrics, type DepartmentScope, type UsageAnalytics,
    type UsageAnalyticsQuery, type UsageMetric,
} from '@/controllers/API/dshUsageAnalytics'
import { calendarDates, usageCalendarWindow, type CalendarPeriod } from './livePeriod'
import { MetricOverview } from './Statistics'
import { TokenBreakdown, UsageHeatmap, UsageResultsTable } from './UsageVisuals'
import { departmentScopes, UsageOrgFilter, UsagePeriodFilter, useUsagePeriod, type DepartmentSelection } from './UsageFilters'
import { formatUsageNumber, metricAmounts, metricKeys, token, type Metric } from './usagePresentation'
import type { ComparisonSort } from './ComparisonMetrics'

type ScopeProps = { tenantId: number; viewerId: string }
const pageSize = 15
const defaultSort: ComparisonSort = { metric: 'tokens', descending: true }

function useUsageReport({ tenantId, viewerId }: ScopeProps, query: UsageAnalyticsQuery | null) {
    return useQuery({
        queryKey: ['dsh', 'usage-analytics', viewerId, tenantId, query],
        queryFn: ({ signal }) => getDshUsageAnalytics(tenantId, query!, signal),
        enabled: query !== null,
        retry: false,
    })
}

function Report({ report, enabled, children }: {
    report: ReturnType<typeof useUsageReport>; enabled: boolean; children: (data: UsageAnalytics) => ReactNode
}) {
    const { t } = useTranslation('usageAnalysis')
    if (!enabled) return null
    if (report.isInitialLoading) return <LoadingState label={t('live.loading')} />
    if (report.isError) {
        const issue = report.error as { status?: number; status_code?: number; code?: string; response?: { status?: number } }
        const status = issue.status ?? issue.response?.status ?? issue.status_code
        const message = status === 422 || issue.code === 'usage_query_budget_exceeded' ? 'queryBudget' : 'loadFailed'
        return <div role="alert" className="usage-inline usage-muted">
            {t('live.' + message)}
            <Button variant="text" onClick={() => void report.refetch()}>{t('live.retry')}</Button>
        </div>
    }
    return report.data ? children(report.data) : null
}

function getWindow(period: CalendarPeriod, granularity: 'day' | 'hour' = 'day') {
    const window = usageCalendarWindow(period)
    return window && { start_at: window.startAt, end_at: window.endAt, granularity }
}

function Overview(props: ScopeProps) {
    const { t } = useTranslation('usageAnalysis')
    const time = useUsagePeriod()
    const [selected, setSelected] = useState<DepartmentSelection[]>([])
    const window = getWindow(time.period)
    const query = window && { ...window, metrics: usageMetrics, department_scopes: departmentScopes(selected), include_previous: true }
    const report = useUsageReport(props, query)
    const name = selected.length > 1 ? t('orgSelection', { count: selected.length }) :
        selected[0]?.node.name ?? t('live.rootScope')
    return <section className="usage-panel usage-overview-panel">
        <div className="usage-toolbar">
            <div className="usage-scope-line">
                <h2>{name}</h2>
                {selected.length === 1 && <span className="usage-muted">{t('live.subtree')}</span>}
            </div>
            <div className="usage-toolbar-controls">
                <UsagePeriodFilter time={time} />
                <UsageOrgFilter value={selected} onChange={setSelected} />
            </div>
        </div>
        {selected.length > 1 && <div className="usage-scope-summary"><span>{selected.map(({ node }) => node.name).join(' / ')}</span></div>}
        <Report report={report} enabled={!!query}>{(data) => <>
            <MetricOverview data={data} />
            <TokenBreakdown data={data} />
            <p className="usage-muted">{data.freshness.data_through
                ? t('live.dataThrough', { date: data.freshness.data_through.slice(0, 16).replace('T', ' ') })
                : t('live.syncUnconfirmed')}</p>
        </>}</Report>
    </section>
}

function PageControls({ page, total, setPage }: { page: number; total: number; setPage: (page: number) => void }) {
    const { t } = useTranslation('usageAnalysis')
    if (!page && total <= pageSize) return null
    return <div className="usage-toolbar-controls usage-muted">
        <span>{t('live.page', { page: page + 1, total: Math.max(1, Math.ceil(total / pageSize)) })}</span>
        <Button size="small" variant="outlined" color="default" disabled={page === 0} onClick={() => setPage(page - 1)}>{t('live.previousPage')}</Button>
        <Button size="small" variant="outlined" color="default" disabled={(page + 1) * pageSize >= total} onClick={() => setPage(page + 1)}>{t('live.nextPage')}</Button>
    </div>
}

function Activity(props: ScopeProps) {
    const { t, i18n } = useTranslation('usageAnalysis')
    const labels = useSelectLabels()
    const time = useUsagePeriod()
    const [selected, setSelected] = useState<DepartmentSelection[]>([])
    const [drill, setDrill] = useState<{ department_id: number; mode: DepartmentScope['mode']; name: string } | null>(null)
    const [group, setGroup] = useState<'department' | 'member'>('department')
    const [metric, setMetric] = useState<UsageMetric>('tokens')
    const [day, setDay] = useState<string | null>(null)
    const [page, setPage] = useState(0)
    const tableWrap = useRef<HTMLDivElement>(null)
    const grainControl = useRef<HTMLDivElement>(null)
    const dayScroll = useRef(0)
    const restoreFocus = useRef(false)
    const hourly = day !== null

    const dates = calendarDates(time.period)
    const window = day ? getWindow({ start: day, end: day }, 'hour') : getWindow(time.period)
    const subtrees = selected.filter(({ mode }) => mode === 'SUBTREE')
    const children = useQueries({
        queries: subtrees.map(({ node }) => ({
            queryKey: ['dsh', 'usage-heat-children', props.viewerId, props.tenantId, node.id],
            queryFn: () => getDepartmentChildrenApi(node.id),
            enabled: group === 'department',
            retry: false,
        })),
    })
    const expanding = group === 'department' && children.some((result) => result.isInitialLoading)
    const expanded = selected.flatMap(({ node, mode }): DepartmentScope[] => {
        const layer = children[subtrees.findIndex((scope) => scope.node.id === node.id)]?.data
        if (mode === 'DIRECT' || !layer?.length) return [{ department_id: node.id, mode }]
        return [
            { department_id: node.id, mode: 'DIRECT' },
            ...layer.map(({ id }) => ({ department_id: id, mode: 'SUBTREE' as const })),
        ]
    })
    const chosenScopes = departmentScopes(selected)
    const groupedScopes = groupedDepartmentScopes(expanded, chosenScopes)
    const scopes = group === 'department' ? groupedScopes :
        drill ? [{ department_id: drill.department_id, mode: drill.mode }] : chosenScopes
    const query: UsageAnalyticsQuery | null = window && !expanding ? {
        ...window, metrics: [metric], group_by: group, department_scopes: scopes, include_zero_members: group === 'member',
        sort: { metric, direction: 'desc' }, limit: pageSize, offset: page * pageSize,
    } : null
    const report = useUsageReport(props, query)
    const displayedRange = report.data?.effective_filters.start_at
    useLayoutEffect(() => {
        if (tableWrap.current) tableWrap.current.scrollLeft = hourly ? 0 : dayScroll.current
        if (hourly && restoreFocus.current) {
            grainControl.current?.querySelector<HTMLButtonElement>('[role="radio"][aria-checked="true"]')?.focus({ preventScroll: true })
            restoreFocus.current = false
        }
    }, [hourly, displayedRange])
    function enterDay(next: string | null, keyboard = false) {
        if (next && !hourly) {
            dayScroll.current = tableWrap.current?.scrollLeft ?? 0
            restoreFocus.current = keyboard
        }
        setDay(next)
        setPage(0)
    }
    const selectedTitle = time.period.start === time.period.end ? time.period.end :
        t('heatDatePage', { from: time.period.start.slice(5).replace('-', '/'), to: time.period.end.slice(5).replace('-', '/'), count: dates.length })
    const peak = report.data?.peak?.[metric]
    return <section className="usage-panel usage-activity">
        <div className="usage-panel-head usage-heat-head">
            <div>
                <h3>{t('activityTitle')}</h3>
                <p className="usage-muted">{t(hourly ? (group === 'department' ? 'heatDeptHourHint' : 'live.heatLegend') :
                    group === 'department' ? 'heatDeptDayHint' : 'live.heatHint')}</p>
            </div>
            <div className="usage-heat-actions">
                <UsagePeriodFilter time={time} label={t('heatPeriod')} onChange={() => enterDay(null)} />
                <Select {...labels} className="usage-heat-metric" aria-label={t('heatMetric')} value={metric}
                    options={usageMetrics.filter((key) => key !== 'active_submissions').map((value) => ({ value, label: t('live.metrics.' + value) }))}
                    onChange={(value) => {
                        if (value === 'tokens' || value === 'absolute_active_seconds' || value === 'relative_active_seconds') {
                            setMetric(value)
                            setPage(0)
                        }
                    }} />
                <UsageOrgFilter value={selected} label={t('heatDepartment')} emptyLabel={t('heatAllDepartments')} allowDirect
                    onChange={(value) => { setSelected(value); setDrill(null); setPage(0) }} />
            </div>
        </div>
        <div className="usage-heat-meta">
            <div className="usage-heat-date-control">
                <Segmented aria-label={t('heatView')} value={group} options={[
                    { value: 'department', label: t('byDepartment') }, { value: 'member', label: t('byMember') },
                ]} onChange={(value) => {
                    if (value === 'department' || value === 'member') { setGroup(value); setDrill(null); setPage(0) }
                }} />
                <Segmented ref={grainControl} aria-label={t('heatGrain')} value={hourly ? 'hour' : 'day'}
                    options={[{ value: 'day', label: t('heatByDay') }, { value: 'hour', label: t('heatByHour') }]}
                    onChange={(value) => enterDay(value === 'hour' ? time.period.end : null)} />
                {hourly ? <div className="usage-heat-hour-date">
                    <span>{t('day')}</span>
                    <Select {...labels} className="usage-heat-date" aria-label={t('day')} value={day}
                        options={dates.map((value) => ({ value, label: value }))}
                        onChange={(value) => { if (typeof value === 'string' && dates.includes(value)) enterDay(value) }} />
                </div> : <span>{selectedTitle}</span>}
                {drill && <Button variant="link" size="small" color="default" onClick={() => { setDrill(null); setPage(0) }}>
                    {drill.name} ×
                </Button>}
            </div>
            {peak?.value != null && peak.bucket_start && peak.availability !== 'unavailable' && <span>{t('heatPeak', {
                time: peak.bucket_start.slice(hourly ? 11 : 5, hourly ? 16 : 10).replace('-', '/'),
                value: metric === 'tokens' ? token(peak.value) : formatUsageNumber(peak.value / 60, i18n.resolvedLanguage),
                unit: metric === 'tokens' ? 'Token' : t('minutes'),
            })}{peak.availability === 'partial' && ' · ' + t('live.partial')}</span>}
        </div>
        {expanding && <LoadingState branded={false} label={t('live.loading')} />}
        <Report report={report} enabled={!!query}>{(data) => <>
            <UsageHeatmap data={data} tableWrap={tableWrap} metric={metric} group={group} hourly={hourly} onDay={enterDay}
                onDepartment={(id, mode, name) => {
                    const department_id = Number(id)
                    if (!Number.isSafeInteger(department_id) || department_id < 1) return
                    setDrill({ department_id, mode, name }); setGroup('member'); setPage(0)
                }} />
            <PageControls page={page} total={data.total_groups} setPage={setPage} />
        </>}</Report>
    </section>
}

function groupedDepartmentScopes(expanded: DepartmentScope[], selected?: DepartmentScope[]) {
    if (!selected) return undefined
    const unique = [...new Map(expanded.map((scope) => [scope.department_id + ':' + scope.mode, scope])).values()]
    return unique.length <= 200 ? unique : selected
}

function apiSort(sort: ComparisonSort): NonNullable<UsageAnalyticsQuery['sort']> {
    return { metric: metricKeys[sort.metric], direction: sort.descending ? 'desc' : 'asc' }
}
function nextSort(current: ComparisonSort, metric: Metric): ComparisonSort {
    return { metric, descending: current.metric !== metric || !current.descending }
}

function Comparison(props: ScopeProps) {
    const { t } = useTranslation('usageAnalysis')
    const labels = useSelectLabels()
    const time = useUsagePeriod()
    const [selected, setSelected] = useState<DepartmentSelection[]>([])
    const [membersSelected, setMembersSelected] = useState<DepartmentSelection[]>([])
    const [perPerson, setPerPerson] = useState(false)
    const [sort, setSort] = useState(defaultSort)
    const [memberSort, setMemberSort] = useState(defaultSort)
    const [membersOpen, setMembersOpen] = useState(false)
    const [memberPage, setMemberPage] = useState(0)
    const window = getWindow(time.period)
    const query: UsageAnalyticsQuery | null = window && selected.length ? {
        ...window, metrics: usageMetrics, group_by: 'department', department_scopes: departmentScopes(selected),
        per_capita: perPerson, limit: selected.length, sort: apiSort(sort),
    } : null
    const memberQuery: UsageAnalyticsQuery | null = window && membersOpen ? {
        ...window, metrics: usageMetrics, group_by: 'member', department_scopes: departmentScopes(membersSelected),
        include_zero_members: true, limit: pageSize, offset: pageSize * memberPage, sort: apiSort(memberSort),
    } : null
    const report = useUsageReport(props, query)
    const members = useUsageReport(props, memberQuery)
    return <section className="usage-panel usage-comparison">
        <div className="usage-panel-head">
            <div><h3>{t('compare')}</h3><p className="usage-muted">{t('compareMultiHint')}</p></div>
            <UsagePeriodFilter time={time} onChange={() => setMemberPage(0)} />
        </div>
        <div className="usage-compare-controls">
            <div className="usage-compare-filter">
                <span className="usage-muted">{t('comparedDepartments')}</span>
                <UsageOrgFilter value={selected} onChange={setSelected} label={t('comparedDepartments')}
                    emptyLabel={t('compareSelectHint')} compare />
            </div>
            <Select {...labels} className="usage-basis-select" aria-label={t('compareBasis')}
                value={perPerson ? 'perPerson' : 'total'} options={[
                    { value: 'total', label: t('total') }, { value: 'perPerson', label: t('perPerson') },
                ]} onChange={(value) => setPerPerson(value === 'perPerson')} />
        </div>
        {selected.length < 2 && <p className="usage-muted usage-compare-note">{t('compareAtLeastTwo')}</p>}
        <Report report={report} enabled={!!query}>{(data) => {
            const rows = data.groups.map((group) => ({
                id: group.group_id, name: group.name, values: perPerson ? data.per_capita?.groups[group.group_id] ?? {} : group.metrics,
            }))
            if (perPerson) rows.sort((a, b) => {
                const left = metricAmounts(a.values)[sort.metric]
                const right = metricAmounts(b.values)[sort.metric]
                if (left === undefined) return right === undefined ? 0 : 1
                if (right === undefined) return -1
                return sort.descending ? right - left : left - right
            })
            return <>
                <UsageResultsTable rows={rows} label={t('department')} sort={sort} onSort={(metric) => setSort(nextSort(sort, metric))}
                    perPerson={perPerson} onSelect={(id) => {
                        const row = data.groups.find((group) => group.group_id === id)
                        const node = selected.find((choice) => String(choice.node.id) === row?.department_id)
                        if (node) { setMembersSelected([node]); setMemberPage(0); setMembersOpen(true) }
                    }} />
                {data.groups_overlap && <p className="usage-muted usage-compare-note">{t('live.overlap')}</p>}
                {perPerson && <p className="usage-muted usage-compare-note">{t('live.averageHint')}</p>}
            </>
        }}</Report>
        <details className="usage-member-list" open={membersOpen} onToggle={(event) => setMembersOpen(event.currentTarget.open)}>
            <summary>{t('memberUsage')}</summary>
            {membersOpen && <>
                <div className="usage-compare-controls">
                    <UsageOrgFilter value={membersSelected} onChange={(value) => { setMembersSelected(value); setMemberPage(0) }} allowDirect />
                </div>
                <Report report={members} enabled={!!memberQuery}>{(data) => <>
                    <UsageResultsTable label={t('members')} sort={memberSort}
                        onSort={(metric) => { setMemberSort(nextSort(memberSort, metric)); setMemberPage(0) }}
                        rows={data.groups.map((group) => ({ id: group.group_id, name: group.name, values: group.metrics }))} />
                    <PageControls page={memberPage} total={data.total_groups} setPage={setMemberPage} />
                </>}</Report>
            </>}
        </details>
    </section>
}

function MetricDefinitions() {
    const { t } = useTranslation('usageAnalysis')
    const [open, setOpen] = useState(false)
    return <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
            <Button variant="outlined" color="default">{t('rules')}</Button>
        </PopoverTrigger>
        <PopoverContent align="end" sideOffset={10} aria-label={t('rules')} className="usage-permission-popover">
            <div className="usage-panel-head">
                <h3>{t('rules')}</h3>
                <Button variant="text" color="default" onClick={() => setOpen(false)}>{t('close')}</Button>
            </div>
            <ul className="space-y-2">
                {['tokenSource', 'submissionDefinition', 'absoluteDefinition', 'relativeDefinition'].map((key) => <li key={key}>{t('live.' + key)}</li>)}
            </ul>
        </PopoverContent>
    </Popover>
}

export function UsageAnalysisLive(props: ScopeProps) {
    const { t } = useTranslation('usageAnalysis')
    const synthetic = document.documentElement.dataset.usagePreview === 'synthetic'
    return <div className="usage-app">
        <div className="usage-page-head">
            <div>
                <div className="usage-title-line"><h1>{t('title')}</h1>
                    <span className="usage-badge">{t(synthetic ? 'live.localPreview' : 'live.syncMode')}</span>
                </div>
                <p className="usage-muted">{t('subtitle')}</p>
            </div>
            <div className="usage-page-actions">
                <MetricDefinitions />
            </div>
        </div>
        <main className="usage-workspace">
            <div className="usage-content usage-dashboard">
                <Overview {...props} />
                <Activity {...props} />
                <Comparison {...props} />
            </div>
        </main>
    </div>
}
