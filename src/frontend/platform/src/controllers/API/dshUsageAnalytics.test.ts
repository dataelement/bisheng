import { afterEach, describe, expect, it, vi } from 'vitest'
import { requiresManagementScope } from '@/controllers/managementScope'
import request from '@/controllers/request'
import { getDshUsageAnalytics, usageMetrics, type UsageAnalyticsQuery } from './dshUsageAnalytics'

const path = '/api/v1/dsh/usage-analytics/query'
const query = {
    start_at: '2026-11-30T00:00:00+08:00',
    end_at: '2026-12-01T00:00:00+08:00',
    granularity: 'day',
    department_scopes: [{ department_id: 9, mode: 'DIRECT' }],
    metrics: usageMetrics,
    include_previous: true,
} satisfies UsageAnalyticsQuery

const response = {
    scope: { tenant_id: 6 },
    effective_filters: {
        ...query, timezone: 'Asia/Shanghai', token_source: 'platform_metered_model_calls', user_ids: [],
    },
    totals: { active_submissions: { value: 0, availability: 'complete', unit: 'rounds', reasons: [] } },
    buckets: [], groups: [], group_buckets: [], total_groups: 0,
    token_models: [], token_breakdown: {}, freshness: {},
}

describe('DSH analytics API', () => {
    afterEach(() => vi.restoreAllMocks())

    it('uses the scoped POST with four metrics and omits a client-supplied tenant in the body', async () => {
        const signal = new AbortController().signal
        const post = vi.spyOn(request, 'post').mockResolvedValue(response)
        expect(requiresManagementScope('POST', path)).toBe(true)
        expect(requiresManagementScope('POST', '/api/v1/dsh/telemetry/events')).toBe(false)
        expect(await getDshUsageAnalytics(6, query, signal)).toBe(response)
        expect(post).toHaveBeenCalledWith(path, { ...query, timezone: 'Asia/Shanghai' }, { signal })
    })

    it('rejects stale tenant and organization responses', async () => {
        const post = vi.spyOn(request, 'post').mockResolvedValue(response)
        await expect(getDshUsageAnalytics(7, query)).rejects.toThrow('Invalid DSH usage analytics response')
        post.mockResolvedValue({ ...response, effective_filters: { ...response.effective_filters, department_scopes: [] } })
        await expect(getDshUsageAnalytics(6, query)).rejects.toThrow('Invalid DSH usage analytics response')
    })
})
