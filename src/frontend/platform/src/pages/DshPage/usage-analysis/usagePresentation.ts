import type { UsageMetric, UsageValues } from '@/controllers/API/dshUsageAnalytics'

export const metricKeys = {
    tokens: 'tokens',
    rounds: 'active_submissions',
    absolute: 'absolute_active_seconds',
    relative: 'relative_active_seconds',
} as const satisfies Record<string, UsageMetric>

export type Metric = keyof typeof metricKeys

export function metricAmounts(values: UsageValues) {
    return {
        tokens: values.tokens?.value ?? undefined,
        rounds: values.active_submissions?.value ?? undefined,
        absolute: values.absolute_active_seconds?.value ?? undefined,
        relative: values.relative_active_seconds?.value ?? undefined,
    }
}

export function formatUsageNumber(value: number, language?: string, digits = 1) {
    const format = new Intl.NumberFormat(language, { maximumFractionDigits: digits })
    const step = 10 ** -digits
    return value > 0 && value < step ? '<' + format.format(step) : format.format(value)
}

export function usageScale(value: number, metric: Metric) {
    if (metric === 'rounds') return { divisor: 1, unit: 'unitRound' }
    if (metric === 'tokens') {
        return value >= 10000
            ? { divisor: 10000, unit: 'tenThousandToken' }
            : { divisor: 1, unit: 'unitToken' }
    }
    if (value > 0 && value < 60) return { divisor: 1, unit: 'seconds' }
    if (value > 0 && value < 3600) return { divisor: 60, unit: 'minutes' }
    return { divisor: 3600, unit: 'hours' }
}

export function formatUsageAmount(value: number, metric: Metric, language?: string, perPerson = false) {
    const { divisor, unit } = usageScale(value, metric)
    const digits = !perPerson && (unit === 'unitToken' || unit === 'unitRound') ? 0 : 1
    return { amount: formatUsageNumber(value / divisor, language, digits), unit }
}

export function heatMetricDisplay(metric: UsageMetric, language?: string) {
    if (metric === 'tokens') return { unit: 'unitToken', divisor: 1, format: token } as const
    if (metric === 'active_submissions') return {
        unit: 'unitRound', divisor: 1, format: (value: number) => formatUsageNumber(value, language, 0),
    } as const
    return { unit: 'minutes', divisor: 60, format: (value: number) => formatUsageNumber(value, language) } as const
}

export const number = (n: number) => n.toLocaleString('zh-CN', { maximumFractionDigits: 1 })
export const token = (n: number) => n >= 1000000 ? (n / 1000000).toFixed(2) + 'M' :
    n >= 1000 ? (n / 1000).toFixed(1) + 'K' : String(n)
