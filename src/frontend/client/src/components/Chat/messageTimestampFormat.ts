import { format, isSameDay, isSameYear, isValid, parseISO, subDays } from 'date-fns';

const legacySaveTime = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;
const cofcoServerOffset = '+08:00';

export function formatMessageTimestamp(
    value: string | undefined,
    formatYesterday: (time: string) => string,
    now = new Date(),
) {
    // Legacy CoFCO chat rows use the deployment's Asia/Shanghai database clock.
    const timestamp = value && legacySaveTime.test(value) ? `${value}${cofcoServerOffset}` : value;
    const date = timestamp ? parseISO(timestamp) : undefined;
    if (!date || !isValid(date)) return null;

    const precise = format(date, 'yyyy-MM-dd HH:mm:ss');
    let label: string;
    if (isSameDay(date, now)) {
        label = format(date, 'HH:mm');
    } else if (isSameDay(date, subDays(now, 1))) {
        label = formatYesterday(format(date, 'HH:mm'));
    } else {
        label = format(date, isSameYear(date, now) ? 'MM-dd HH:mm' : 'yyyy-MM-dd HH:mm');
    }
    return { label, precise };
}
