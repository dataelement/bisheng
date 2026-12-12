import { formatISO } from 'date-fns';
import { formatMessageTimestamp } from './messageTimestampFormat';

const now = new Date(2026, 0, 1, 12, 0);
const yesterday = (time: string) => `Yesterday ${time}`;

describe('formatMessageTimestamp', () => {
    it.each([
        ['2026-01-01T00:03:09', '00:03', '2026-01-01 00:03:09'],
        ['2025-12-31T23:58:07', 'Yesterday 23:58', '2025-12-31 23:58:07'],
        ['2026-03-02T01:07:08', '03-02 01:07', '2026-03-02 01:07:08'],
        ['2024-02-29T17:08:09', '2024-02-29 17:08', '2024-02-29 17:08:09'],
    ])('formats %s in the browser calendar', (value, label, precise) => {
        const withBrowserOffset = formatISO(new Date(value));
        expect(formatMessageTimestamp(withBrowserOffset, yesterday, now)).toEqual({ label, precise });
    });

    it('treats legacy unzoned save times as CoFCO server times', () => {
        const reference = new Date('2026-01-01T00:01:00+08:00');
        expect(formatMessageTimestamp('2026-01-01T00:00:59', yesterday, reference)).toEqual(
            formatMessageTimestamp('2026-01-01T00:00:59+08:00', yesterday, reference),
        );
    });

    it.each([undefined, '', 'invalid'])('hides an absent or invalid save time (%s)', (value) => {
        expect(formatMessageTimestamp(value, yesterday, now)).toBeNull();
    });
});
