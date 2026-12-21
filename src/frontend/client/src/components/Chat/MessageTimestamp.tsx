import { Tooltip } from '@bisheng/ui';
import { useLocalize } from '~/hooks';
import { formatMessageTimestamp } from './messageTimestampFormat';

interface MessageTimestampProps {
    savedAt?: string;
}

export function MessageTimestamp({ savedAt }: MessageTimestampProps) {
    const localize = useLocalize();
    const timestamp = formatMessageTimestamp(savedAt, (time) => `${localize('com_ui_date_yesterday')} ${time}`);
    if (!timestamp) return null;

    return (
        <Tooltip content={timestamp.precise}>
            <time dateTime={savedAt} tabIndex={0} className="mt-1 block w-fit text-caption text-text-3 tabular-nums">
                {timestamp.label}
            </time>
        </Tooltip>
    );
}
