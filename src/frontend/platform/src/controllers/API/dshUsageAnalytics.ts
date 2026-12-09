import request from '@/controllers/request'

export const usageMetrics = ['tokens', 'active_submissions', 'absolute_active_seconds', 'relative_active_seconds'] as const
export type UsageMetric = typeof usageMetrics[number]

export interface UsageValue {
    value: number | null
    unit: 'tokens' | 'rounds' | 'seconds'
    availability: 'complete' | 'partial' | 'unavailable'
    reasons: string[]
}

export type UsageValues = Partial<Record<UsageMetric, UsageValue>>
export type DepartmentScope = { department_id: number; mode: 'DIRECT' | 'SUBTREE' }

export interface UsageAnalyticsQuery {
    start_at: string
    end_at: string
    granularity: 'day' | 'hour'
    metrics: readonly UsageMetric[]
    department_scopes?: DepartmentScope[]
    user_ids?: number[]
    group_by?: 'department' | 'member'
    include_zero_members?: boolean
    include_previous?: boolean
    per_capita?: boolean
    sort?: { metric: UsageMetric; direction: 'asc' | 'desc' }
    offset?: number
    limit?: number
}

export interface UsageBucket {
    start_at: string
    end_at: string
    metrics: UsageValues
}

export interface UsageGroup {
    group_id: string
    name: string
    department_id?: string
    mode?: DepartmentScope['mode']
    historical?: boolean
    metrics: UsageValues
}

export interface UsageAnalytics {
    scope: { tenant_id: number }
    effective_filters: Required<Pick<UsageAnalyticsQuery, 'start_at' | 'end_at' | 'granularity' | 'department_scopes' | 'user_ids'>> & {
        timezone: 'Asia/Shanghai'
        token_source: 'platform_metered_model_calls'
    }
    totals: UsageValues
    buckets: UsageBucket[]
    groups: UsageGroup[]
    group_buckets: { group_id: string; buckets: UsageBucket[] }[]
    peak?: Partial<Record<UsageMetric, UsageValue & { group_id: string | null; bucket_start: string | null }>>
    total_groups: number
    groups_overlap: boolean
    per_capita?: { denominator_policy: 'current_directory_all'; groups: Record<string, UsageValues> }
    previous?: { changes: Partial<Record<UsageMetric, { rate: number | null; reasons?: string[] }>> }
    token_breakdown: Partial<Record<'input_without_cache_read' | 'cache_read' | 'output' | 'input_tokens' | 'output_tokens', UsageValue>>
    token_models: { model_id: string; model_name: string; tokens: UsageValue }[]
    freshness: { support_from: string | null; data_through: string | null; last_sync_at: string | null }
}

export async function getDshUsageAnalytics(tenantId: number, query: UsageAnalyticsQuery, signal?: AbortSignal) {
    const data: UsageAnalytics = await request.post('/api/v1/dsh/usage-analytics/query', {
        ...query, timezone: 'Asia/Shanghai',
    }, { signal })
    const filters = data?.effective_filters
    const sameDepartments = (filters?.department_scopes ?? []).length === (query.department_scopes ?? []).length &&
        (query.department_scopes ?? []).every((scope) => filters?.department_scopes?.some((returned) =>
            returned.department_id === scope.department_id && returned.mode === scope.mode))
    const sameUsers = (filters?.user_ids ?? []).length === (query.user_ids ?? []).length &&
        (query.user_ids ?? []).every((id) => filters?.user_ids?.includes(id))
    if (data?.scope?.tenant_id !== tenantId || !filters || !sameDepartments || !sameUsers ||
        filters.timezone !== 'Asia/Shanghai' || filters.token_source !== 'platform_metered_model_calls' ||
        Date.parse(filters.start_at) !== Date.parse(query.start_at) || Date.parse(filters.end_at) !== Date.parse(query.end_at) ||
        filters.granularity !== query.granularity || !data.totals || !data.freshness || !data.token_breakdown ||
        !Array.isArray(data.buckets) || !Array.isArray(data.groups) || !Array.isArray(data.group_buckets) ||
        !Array.isArray(data.token_models) || !Number.isSafeInteger(data.total_groups) || data.total_groups < 0) {
        throw new Error('Invalid DSH usage analytics response')
    }
    return data
}
