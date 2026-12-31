import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { getDshUsageAnalytics, type UsageAnalytics, type UsageAnalyticsQuery, type UsageValue } from '@/controllers/API/dshUsageAnalytics'
import { UsageAnalysisLive } from './UsageAnalysisLive'
import { formatUsageAmount, token } from './usagePresentation'
import { UsageResultsTable } from './UsageVisuals'

vi.mock('react-i18next', () => ({
    useTranslation: () => ({
        t: (key: string, values?: { value?: string; unit?: string; scope?: string }) => {
            if (key === 'heatPeak') return key + ' ' + values?.value + ' ' + values?.unit
            if (key === 'tokenPerDay' || key === 'runtimePerDay') return key + ' ' + values?.unit
            if (key === 'heatLegendDay') return key + ' ' + values?.scope
            return key
        },
        i18n: { language: 'zh-Hans', resolvedLanguage: 'zh-Hans' },
    }),
}))
vi.mock('recharts', async (importOriginal) => ({
    ...await importOriginal<typeof import('recharts')>(),
    ResponsiveContainer: () => null,
}))
vi.mock('@/controllers/API/dshUsageAnalytics', async (importOriginal) => ({
    ...await importOriginal<typeof import('@/controllers/API/dshUsageAnalytics')>(),
    getDshUsageAnalytics: vi.fn(),
}))

const metric = (value: number | null, unit: UsageValue['unit']): UsageValue => ({
    value, unit, availability: value === null ? 'unavailable' : 'complete', reasons: [],
})

function response(query: UsageAnalyticsQuery, metrics: UsageAnalytics['totals']): UsageAnalytics {
    const { start_at, end_at, granularity } = query
    return {
        scope: { tenant_id: 6 },
        effective_filters: {
            start_at, end_at, granularity, department_scopes: [], user_ids: [],
            timezone: 'Asia/Shanghai', token_source: 'platform_metered_model_calls',
        },
        totals: metrics, buckets: [{ start_at, end_at, metrics }],
        groups: [], group_buckets: [], total_groups: 0, groups_overlap: false,
        token_models: [], token_breakdown: {},
        freshness: { support_from: null, data_through: end_at, last_sync_at: end_at },
    }
}

function renderDashboard() {
    return render(
        <QueryClientProvider client={new QueryClient()}>
            <UsageAnalysisLive tenantId={6} viewerId="42" />
        </QueryClientProvider>,
    )
}

beforeEach(() => {
    vi.mocked(getDshUsageAnalytics).mockReset()
})

it('shows small usage in its natural units while keeping zero distinct from unavailable', async () => {
    vi.mocked(getDshUsageAnalytics).mockImplementation(async (_, query) => response(query, {
        tokens: metric(200, 'tokens'),
        active_submissions: metric(0, 'rounds'),
        absolute_active_seconds: metric(45, 'seconds'),
        relative_active_seconds: metric(null, 'seconds'),
    }))
    renderDashboard()

    const tokens = within(await screen.findByRole('region', { name: 'tokens' }))
    expect(tokens.getByText('200')).toBeTruthy()
    expect(tokens.getByText('unitToken')).toBeTruthy()
    expect(within(screen.getByRole('region', { name: 'rounds' })).getByText('0')).toBeTruthy()

    const runtime = within(screen.getByRole('region', { name: 'runtime' }))
    expect(runtime.getByText('45')).toBeTruthy()
    expect(runtime.getByText('seconds')).toBeTruthy()
    expect(runtime.getByText('—')).toBeTruthy()
    expect(runtime.getByRole('img', { name: 'runtimePerDay seconds' })).toBeTruthy()
    expect(tokens.getByRole('img', { name: 'tokenPerDay unitToken' })).toBeTruthy()
    expect(screen.queryByText('noBase')).toBeNull()

    expect(screen.queryByRole('button', { name: /^(review|analysis)$/i })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'rules' }))
    expect(screen.getByText('live.submissionDefinition')).toBeTruthy()
})

it('scales the token total and the daily chart independently', async () => {
    vi.mocked(getDshUsageAnalytics).mockImplementation(async (_, query) => {
        const result = response(query, { tokens: metric(9_274_035_000, 'tokens') })
        result.buckets[0].metrics = { tokens: metric(825_000_000, 'tokens') }
        return result
    })
    renderDashboard()

    const card = within(await screen.findByRole('region', { name: 'tokens' }))
    expect(card.getByText('9.27')).toBeTruthy()
    expect(card.getByText('billionToken')).toBeTruthy()
    expect(card.getByRole('img', { name: 'tokenPerDay millionToken' })).toBeTruthy()
})

it.each([
    [10_000, '10,000', 'unitToken'],
    [999_999, '999,999', 'unitToken'],
    [1_000_000, '1', 'millionToken'],
    [999_990_000, '999.99', 'millionToken'],
    [999_994_999, '999.99', 'millionToken'],
    [999_995_000, '<1', 'billionToken'],
    [999_999_999, '<1', 'billionToken'],
    [1_000_000_000, '1', 'billionToken'],
    [1_010_000_000, '1.01', 'billionToken'],
])('formats %i tokens at the correct magnitude', (value, amount, unit) => {
    expect(formatUsageAmount(value, 'tokens', 'zh-Hans')).toEqual({ amount, unit })
})

it.each([
    [1_005_000, 'millionToken', '1.01M'],
    [1_005_000_000, 'billionToken', '1.01B'],
])('rounds %i tokens consistently across the overview and heatmap', (value, unit, compact) => {
    expect(formatUsageAmount(value, 'tokens', 'zh-Hans')).toEqual({ amount: '1.01', unit })
    expect(token(value)).toBe(compact)
})

it('keeps billion-scale heatmap totals compact', () => {
    expect(token(999_999)).toBe('<1M')
    expect(token(1_000_000)).toBe('1.00M')
    expect(token(999_999_999)).toBe('<1B')
    expect(token(1_000_000_000)).toBe('1.00B')
    expect(token(9_274_035_000)).toBe('9.27B')
})

it('keeps raw units for small per-person values in department and member comparisons', () => {
    const values = {
        tokens: metric(200, 'tokens'),
        active_submissions: metric(0.01, 'rounds'),
        relative_active_seconds: metric(25, 'seconds'),
        absolute_active_seconds: metric(90, 'seconds'),
    }
    render(<UsageResultsTable rows={[{ id: '6', name: 'Team', values }]} label="Department"
        sort={{ metric: 'tokens', descending: true }} onSort={vi.fn()} perPerson />)

    const table = within(screen.getByRole('table'))
    expect(table.getByText('200 unitToken')).toBeTruthy()
    expect(table.getByText('<0.1')).toBeTruthy()
    expect(table.getByText('25 seconds')).toBeTruthy()
    expect(table.getByText('1.5 minutes')).toBeTruthy()
})

it('uses the server peak across heatmap pages and labels incomplete coverage', async () => {
    vi.mocked(getDshUsageAnalytics).mockImplementation(async (_, query) => {
        const result = response(query, { tokens: metric(6000, 'tokens') })
        if (query.group_by !== 'department') return result

        const group = { group_id: query.offset ? '2' : '1', name: 'Team', metrics: { tokens: metric(2000, 'tokens') } }
        return {
            ...result,
            groups: [group], total_groups: 16,
            group_buckets: [{
                group_id: group.group_id,
                buckets: [{ start_at: query.start_at, end_at: query.end_at, metrics: group.metrics }],
            }],
            peak: { tokens: {
                ...metric(4000, 'tokens'), group_id: '3', bucket_start: query.start_at, availability: 'partial',
            } },
        }
    })
    renderDashboard()

    expect(await screen.findByText('heatPeak 4.0K unitToken · live.partial')).toBeTruthy()
    expect(screen.getByText('heatLegendDay heatScopeDepartment')).toBeTruthy()
    expect(screen.queryByText(/heatPeak 6.0K/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'live.nextPage' }))
    expect(await screen.findByRole('button', { name: 'live.previousPage' })).toBeTruthy()
    expect(screen.getByText('heatPeak 4.0K unitToken · live.partial')).toBeTruthy()
})

it('uses raw submission counts for heatmap cells, totals and peaks at both time grains', async () => {
    vi.mocked(getDshUsageAnalytics).mockImplementation(async (_, query) => {
        const hourly = query.granularity === 'hour'
        const counts = { active_submissions: metric(hourly ? 3 : 12, 'rounds') }
        const result = response(query, counts)
        if (query.metrics.length !== 1 || !query.metrics.includes('active_submissions')) return result

        const group = { group_id: '1', name: 'Heatmap team', metrics: counts }
        const buckets = [result.buckets[0]]
        if (hourly) {
            buckets.push(
                { ...buckets[0], start_at: query.start_at.replace('T00:', 'T01:'), metrics: { active_submissions: metric(0, 'rounds') } },
                { ...buckets[0], start_at: query.start_at.replace('T00:', 'T02:'), metrics: { active_submissions: metric(null, 'rounds') } },
            )
        }
        return {
            ...result, buckets, groups: [group], total_groups: 1,
            group_buckets: [{ group_id: group.group_id, buckets }],
            peak: { active_submissions: { ...counts.active_submissions, group_id: '1', bucket_start: query.start_at } },
        }
    })
    renderDashboard()

    fireEvent.click(screen.getByRole('combobox', { name: 'heatMetric' }))
    fireEvent.click(await screen.findByRole('option', { name: 'hourRounds' }))
    expect(await screen.findByText('heatPeak 12 unitRound')).toBeTruthy()
    const dayRow = within(screen.getByRole('row', { name: /Heatmap team/ }))
    expect(dayRow.getByRole('button', { name: /12 unitRound$/ }).textContent).toBe('12')
    expect(dayRow.getAllByRole('cell').at(-1)?.textContent).toBe('12')
    expect(getDshUsageAnalytics).toHaveBeenCalledWith(6, expect.objectContaining({
        granularity: 'day', metrics: ['active_submissions'], group_by: 'department',
    }), expect.any(AbortSignal))

    fireEvent.click(screen.getByRole('radio', { name: 'heatByHour' }))
    expect(await screen.findByText('heatPeak 3 unitRound')).toBeTruthy()
    const hourRow = within(screen.getByRole('row', { name: /Heatmap team/ }))
    expect(hourRow.getByLabelText(/3 unitRound$/).textContent).toBe('3')
    expect(hourRow.getByLabelText(/0 unitRound$/).textContent).toBe('·')
    expect(hourRow.getByLabelText(/live.unavailable$/).textContent).toBe('—')
    expect(hourRow.getAllByRole('cell').at(-1)?.textContent).toBe('3')
    expect(getDshUsageAnalytics).toHaveBeenCalledWith(6, expect.objectContaining({
        granularity: 'hour', metrics: ['active_submissions'], group_by: 'department',
    }), expect.any(AbortSignal))
})
