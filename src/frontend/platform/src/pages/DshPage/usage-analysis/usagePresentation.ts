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

const million = 1_000_000
const billion = 1_000_000_000
// At two decimal places, 999.995 million rounds up to a whole billion.
const roundsToBillion = (value: number) => value >= billion - million * 0.005 && value < billion

export function usageScale(value: number, metric: Metric) {
    if (metric === 'rounds') return { divisor: 1, unit: 'unitRound' }
    if (metric === 'tokens') {
        if (value >= billion) return { divisor: billion, unit: 'billionToken' }
        if (value >= million) return { divisor: million, unit: 'millionToken' }
        return { divisor: 1, unit: 'unitToken' }
    }
    if (value > 0 && value < 60) return { divisor: 1, unit: 'seconds' }
    if (value > 0 && value < 3600) return { divisor: 60, unit: 'minutes' }
    return { divisor: 3600, unit: 'hours' }
}

export function formatUsageAmount(value: number, metric: Metric, language?: string, perPerson = false) {
    if (metric === 'tokens' && roundsToBillion(value)) return { amount: '<1', unit: 'billionToken' }
    const { divisor, unit } = usageScale(value, metric)
    const digits = metric === 'tokens' && divisor > 1 ? 2 :
        !perPerson && (unit === 'unitToken' || unit === 'unitRound') ? 0 : 1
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
// Match the overview's decimal rounding while keeping compact labels fixed-width.
const compactTokenFormat = (digits: number) => new Intl.NumberFormat('en-US', {
    useGrouping: false, minimumFractionDigits: digits, maximumFractionDigits: digits,
})
const compactThousands = compactTokenFormat(1)
const compactMillionsAndBillions = compactTokenFormat(2)

export function token(n: number) {
    if (n >= billion) return compactMillionsAndBillions.format(n / billion) + 'B'
    if (roundsToBillion(n)) return '<1B'
    if (n >= million) return compactMillionsAndBillions.format(n / million) + 'M'
    if (n >= 999_950) return '<1M'
    return n >= 1000 ? compactThousands.format(n / 1000) + 'K' : String(n)
}
