import { Outlined } from 'bisheng-icons';
import { emitAreaTextEvent, EVENT_TYPE } from '../useAreaText';
import { useLocalize } from '~/hooks';
import { formatStrTime } from '~/utils';
import '~/components/Chat/message-actions.css';

interface ClientUserActionsProps {
    text: string;
    canResend: boolean;
    searchUrl?: string;
    createTime?: string;
}

export function ClientUserActions({ text, canResend, searchUrl, createTime }: ClientUserActionsProps) {
    const localize = useLocalize();
    const handleResend = (send: boolean) => emitAreaTextEvent({ action: EVENT_TYPE.RE_ENTER, autoSend: send, text });
    const actions = [
        canResend && { label: localize('com_ui_edit'), Icon: Outlined.Edit, onClick: () => handleResend(false) },
        canResend && { label: localize('appChat.resend'), Icon: Outlined.Refresh, onClick: () => handleResend(true) },
        searchUrl && { label: localize('com_ui_search'), Icon: Outlined.Search, onClick: () => window.open(searchUrl + encodeURIComponent(text)) },
    ].filter((action) => !!action);
    return <div className="dsh-message-actions flex items-center justify-end">
        {createTime && <time className="dsh-message-time">{formatStrTime(createTime, localize('shared:app_chat.timestamp_format'))}</time>}
        {actions.map(({ label, Icon, onClick }) => (
            <button key={label} type="button" className="dsh-message-action" title={label} aria-label={label} onClick={onClick}>
                <Icon aria-hidden />
            </button>
        ))}
    </div>;
}
