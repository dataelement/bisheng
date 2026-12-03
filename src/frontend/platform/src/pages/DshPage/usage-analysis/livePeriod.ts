const DAY_MS = 86_400_000
const SHANGHAI_OFFSET = '+08:00'
export type PeriodPreset = 'today' | 'yesterday' | '7d' | '14d' | '30d' | 'month' | 'lastMonth' | 'custom'
export type CalendarPeriod = { start: string; end: string }

function dayKey(at: number) {
    return new Date(at).toISOString().slice(0, 10)
}

export function livePeriod(preset: Exclude<PeriodPreset, 'custom'>, now = new Date()): CalendarPeriod {
    const currentDay = dayKey(now.getTime() + 8 * 3_600_000)
    const last = Date.parse(currentDay) - DAY_MS
    const yesterday = dayKey(last)
    if (preset === 'today') return { start: currentDay, end: currentDay }
    if (preset === 'yesterday') return { start: yesterday, end: yesterday }
    const [year, month] = currentDay.split('-').map(Number)
    if (preset === 'month') {
        const start = `${currentDay.slice(0, 7)}-01`
        return { start, end: yesterday < start ? start : yesterday }
    }
    if (preset === 'lastMonth') {
        return { start: dayKey(Date.UTC(year, month - 2, 1)), end: dayKey(Date.UTC(year, month - 1, 0)) }
    }
    return { start: dayKey(last - (Number.parseInt(preset, 10) - 1) * DAY_MS), end: yesterday }
}

export function calendarDates(period: CalendarPeriod) {
    if (!usageCalendarWindow(period)) return []
    const from = Date.parse(period.start)
    return Array.from({ length: (Date.parse(period.end) - from) / DAY_MS + 1 }, (_, index) => dayKey(from + index * DAY_MS))
}

export function usageCalendarWindow({ start, end }: CalendarPeriod) {
    const from = Date.parse(start)
    const through = Date.parse(end)
    if (!Number.isFinite(from) || !Number.isFinite(through) || through < from || through - from >= 366 * DAY_MS) {
        return null
    }
    if (dayKey(from) !== start || dayKey(through) !== end) return null
    return {
        startAt: `${start}T00:00:00${SHANGHAI_OFFSET}`,
        endAt: `${dayKey(through + DAY_MS)}T00:00:00${SHANGHAI_OFFSET}`,
    }
}
