import { Button } from '@bisheng/ui'
import { useTranslation } from 'react-i18next'
import type { MutableRefObject } from 'react'
import type { UsageAnalytics, UsageBucket, UsageMetric, UsageValue, UsageValues } from '@/controllers/API/dshUsageAnalytics'
import { ComparisonLegend, ComparisonMetricCells, ComparisonMetricHeadings, type ComparisonSort } from './ComparisonMetrics'
import { formatUsageAmount, heatMetricDisplay, metricAmounts, metricKeys, number, type Metric } from './usagePresentation'

const heatBands = {
    member: {
        unitToken: { day: [10000, 40000, 80000, 160000], hour: [2000, 8000, 20000, 40000] },
        unitRound: { day: [2, 5, 10, 20], hour: [1, 2, 4, 8] },
        minutes: { day: [15, 30, 60, 120], hour: [5, 15, 30, 45] },
    },
    department: {
        unitToken: { day: [50000, 200000, 450000, 800000], hour: [5000, 25000, 60000, 130000] },
        unitRound: { day: [5, 15, 30, 60], hour: [2, 5, 10, 20] },
        minutes: { day: [30, 90, 180, 360], hour: [15, 40, 75, 150] },
    },
}

export function UsageHeatmap({ data, metric, hourly, group, onDay, onDepartment, tableWrap }: {
    data: UsageAnalytics
    metric: UsageMetric
    hourly: boolean
    group: 'member' | 'department'
    onDay: (day: string, keyboard?: boolean) => void
    onDepartment: (id: string, mode: 'DIRECT' | 'SUBTREE', name: string) => void
    tableWrap: MutableRefObject<HTMLDivElement | null>
}) {
    const { t, i18n } = useTranslation('usageAnalysis')
    const { buckets, groups, group_buckets: series } = data
    const { unit, divisor, format } = heatMetricDisplay(metric, i18n.resolvedLanguage)
    const bands = [0, ...heatBands[group][unit][hourly ? 'hour' : 'day'], Infinity]
    const amount = (value: number | null | undefined) => value == null ? null : value / divisor
    const byGroup = new Map(series.map((row) => [row.group_id, row.buckets]))
    const compact = !hourly && buckets.length > 14
    const valueUnit = t(unit)
    const dayLabel = (date: string) => date.slice(5, 10).replace('-', '/')
    function renderCells(rowName: string, rowBuckets: UsageBucket[]) {
        const byDate = new Map(rowBuckets.map((point) => [point.start_at, point]))
        return buckets.map(({ start_at }) => {
            const metricValue = byDate.get(start_at)?.metrics[metric]
            const value = amount(metricValue?.value)
            const description = value == null ? t('live.unavailable') : format(value) + ' ' + valueUnit +
                (metricValue?.availability === 'partial' ? ' · ' + t('live.partial') : '')
            const title = rowName + ' · ' + start_at.slice(0, hourly ? 16 : 10).replace('T', ' ') + ' · ' + description
            const cellProps = {
                className: 'usage-cell', 'data-level': value == null ? 0 : bands.findIndex((limit) => value <= limit),
                'data-value': value ?? undefined, 'aria-label': title, title,
            }
            const shown = value == null ? '—' : compact && value > 0 ? <span className="sr-only">{description}</span> :
                value === 0 ? '·' : format(value)
            const cell = <>{shown}{metricValue?.availability === 'partial' && <sup>*</sup>}</>
            return <td key={start_at}>{hourly ? <span {...cellProps}>{cell}</span> :
                <button type="button" {...cellProps} onClick={(event) => onDay(start_at.slice(0, 10), event.detail === 0)}>{cell}</button>}
            </td>
        })
    }
    return <>
        <div ref={tableWrap} className="usage-table-wrap">
            <table className={`usage-heatmap ${hourly ? 'usage-heatmap-hour' : ''} ${compact ? 'usage-heatmap-compact' : ''}`}
                data-single-day={!hourly && buckets.length === 1 ? true : undefined}
                style={compact ? { minWidth: 202 + buckets.length * 15 } : undefined}>
                {compact && <colgroup><col className="usage-heat-name-col" /><col span={buckets.length} /><col className="usage-heat-total-col" /></colgroup>}
                <thead><tr>
                    <th scope="col">{t(group === 'member' ? 'members' : 'department')}</th>
                    {buckets.map(({ start_at }, index) => {
                        const date = start_at.slice(0, 10)
                        const show = !compact || index === 0 || index === buckets.length - 1 || index % 7 === 0
                        return <th scope="col" key={start_at} title={start_at.slice(0, hourly ? 16 : 10)}>
                            {hourly ? start_at.slice(11, 13) : <button type="button" className="usage-date-heading"
                                aria-label={t('live.viewHours', { day: date })} onClick={() => onDay(date, true)}>
                                <span className={show ? undefined : 'sr-only'}>{dayLabel(date)}</span>
                            </button>}
                        </th>
                    })}
                    <th scope="col">{t(hourly ? 'dayTotal' : 'periodTotal')}</th>
                </tr></thead>
                <tbody>
                    {groups.map((row) => {
                        const value = amount(row.metrics[metric]?.value)
                        const rowName = row.group_id === 'unassigned' ? t('live.unassigned') :
                            row.mode === 'DIRECT' ? t('directOrg', { org: row.name }) : row.name
                        return <tr key={row.group_id}>
                            <th scope="row">{row.department_id && !row.historical && row.mode
                                ? <Button variant="link" color="default" size="small"
                                    onClick={() => onDepartment(row.department_id!, row.mode!, row.name)}>{rowName}</Button>
                                : <span className="usage-heat-member">{rowName}</span>}</th>
                            {renderCells(rowName, byGroup.get(row.group_id) ?? [])}
                            <td className="usage-day-total">{value == null ? '—' : format(value)}
                                {row.metrics[metric]?.availability === 'partial' && <sup>*</sup>}</td>
                        </tr>
                    })}
                    {!groups.length && <tr><td colSpan={buckets.length + 2} className="usage-empty">{t('empty')}</td></tr>}
                </tbody>
            </table>
        </div>
        <div className="usage-heat-legend">
            <span>{t(hourly ? 'heatLegend' : 'heatLegendDay', {
                unit: valueUnit, scope: t(group === 'department' ? 'heatScopeDepartment' : 'heatScopePerson'),
            })}</span>
            {bands.map((limit, level) => <span className="usage-heat-key" key={limit}>
                <i data-level={level} aria-hidden="true" />
                {level === 0 ? '0' : Number.isFinite(limit) ? '≤ ' + format(limit) : '> ' + format(bands[level - 1])}
            </span>)}
            <span className="usage-heat-reading-hint">{t('live.heatQuality')}</span>
        </div>
    </>
}

export function UsageResultsTable({ rows, label, sort, onSort, onSelect, perPerson }: {
    rows: { id: string; name: string; values: UsageValues }[]
    label: string
    sort: ComparisonSort
    onSort: (metric: Metric) => void
    onSelect?: (id: string) => void
    perPerson?: boolean
}) {
    const { t } = useTranslation('usageAnalysis')
    if (!rows.length) return <p className="usage-muted">{t('empty')}</p>
    const display = rows.map((row) => ({
        ...row, amounts: metricAmounts(row.values),
        partial: new Set((Object.keys(metricKeys) as Metric[]).filter((key) => row.values[metricKeys[key]]?.availability === 'partial')),
    }))
    const roundScale = Math.max(1, ...display.map(({ amounts }) => amounts.rounds ?? 0))
    const timeScale = Math.max(1, ...display.map(({ amounts }) => amounts.absolute ?? 0))
    return <>
        <div className="usage-table-wrap">
            <table className={`usage-compare-chart ${onSelect ? 'usage-department-chart' : 'usage-member-chart'}`}>
                <thead><tr>
                    <th scope="col">{label}</th>
                    <ComparisonMetricHeadings sort={sort} onSort={onSort} perPerson={perPerson} />
                </tr></thead>
                <tbody>{display.map(({ id, name, amounts, partial }) => <tr key={id}>
                    <th scope="row">{onSelect ? <Button variant="link" color="default" size="small"
                        onClick={() => onSelect(id)}>{name}</Button> : name}</th>
                    <ComparisonMetricCells values={amounts} partial={partial} roundScale={roundScale}
                        timeScale={timeScale} perPerson={perPerson} />
                </tr>)}</tbody>
            </table>
        </div>
        <ComparisonLegend />
        {display.some(({ partial }) => partial.size > 0) && <p className="usage-muted usage-compare-note">* {t('live.partial')}</p>}
    </>
}

export function TokenBreakdown({ data }: { data: UsageAnalytics }) {
    const { t, i18n } = useTranslation('usageAnalysis')
    const total = data.totals.tokens
    const splitKeys = ['input_without_cache_read', 'cache_read', 'output'] as const
    const hasSplit = splitKeys.every((key) => data.token_breakdown[key]?.availability === 'complete')
    const types: { id: string; value?: UsageValue; hint?: string; title?: string }[] = hasSplit ? [
        { id: 'input', value: data.token_breakdown.input_without_cache_read, hint: 'inputMeaning' },
        { id: 'cache', value: data.token_breakdown.cache_read, hint: 'cacheMeaning' },
        { id: 'output', value: data.token_breakdown.output, hint: 'outputMeaning' },
    ] : [
        { id: 'input', value: data.token_breakdown.input_tokens, title: t('live.parts.input_tokens') },
        { id: 'output', value: data.token_breakdown.output_tokens },
    ]
    const share = (item?: UsageValue) => total?.availability === 'complete' && total.value && item?.availability === 'complete' && item.value != null
        ? 100 * item.value / total.value : null
    const valueLabel = (item?: UsageValue) => {
        if (item?.value == null) return '—'
        const { amount, unit } = formatUsageAmount(item.value, 'tokens', i18n.resolvedLanguage)
        return amount + ' ' + t(unit) + (item.availability === 'partial' ? ' *' : '')
    }
    const shareLabel = (item?: UsageValue) => {
        const ratio = share(item)
        return ratio == null ? '' : number(ratio) + '%'
    }
    return <details className="usage-token-breakdown">
        <summary>{t('tokenBreakdown')}</summary>
        <p className="usage-token-total"><span>{t('totalTokenCaption')}</span> <strong>{valueLabel(total)}</strong></p>
        {total?.value != null && total.value > 0 ? <div className="usage-token-breakdown-grid">
            <section className="usage-token-models">
                <h4>{t('tokenByModel')}</h4>
                <p className="usage-muted">{t('tokenModelHint')}</p>
                <ul>{data.token_models.map(({ model_id, model_name, tokens }) => <li key={model_id}>
                    <div className="usage-token-line"><span>{model_name}</span>
                        <span><strong>{valueLabel(tokens)}</strong><small>{shareLabel(tokens)}</small></span>
                    </div>
                    {share(tokens) != null && <div className="usage-token-model-track" aria-hidden="true">
                        <span style={{ width: shareLabel(tokens) }} />
                    </div>}
                </li>)}</ul>
            </section>
            <section className="usage-token-types">
                <h4>{t('tokenByType')}</h4>
                <p className="usage-muted">{t(hasSplit ? 'tokenTypeHint' : 'live.splitUnavailable')}</p>
                {hasSplit && total.availability === 'complete' && <div className="usage-token-type-stack" aria-hidden="true">
                    {types.filter(({ value }) => (value?.value ?? 0) > 0).map(({ id, value }) =>
                        <span data-token-type={id} key={id} style={{ width: shareLabel(value) }} />)}
                </div>}
                <ul>{types.map(({ id, value, hint, title }) => <li className="usage-token-type-line" key={id}>
                    <i data-token-type={id} aria-hidden="true" />
                    <span>{title ?? t(id)}{hint && <small>{t(hint)}</small>}</span>
                    <span><strong>{valueLabel(value)}</strong><small>{shareLabel(value)}</small></span>
                </li>)}</ul>
            </section>
        </div> : <p className="usage-empty">{t(total?.value == null ? 'live.unavailable' : 'empty')}</p>}
    </details>
}
