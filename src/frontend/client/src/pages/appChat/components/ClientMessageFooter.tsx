import { CopyMessageAction } from '@bisheng/chat';
import { useLocalize } from '~/hooks';
import { splitMessageContent, type ChatMessage } from '@bisheng/chat/core';
import type { RefObject } from 'react';
import { useParams } from 'react-router-dom';
import type { ChatMessageType } from '~/@types/chat';
import CitationReferencesDrawer, { type CitationReferencesDesktopPayload } from '~/components/Chat/Messages/Content/CitationReferencesDrawer';
import { ExportSelectionButton } from '~/components/Chat/MessageSelection';
import { TextToSpeechButton } from '~/components/Voice/TextToSpeechButton';
import { copyText, formatStrTime } from '~/utils';
import MessageButtons from './MessageButtons';

interface ClientMessageFooterProps {
    message: ChatMessage;
    contentRef: RefObject<HTMLDivElement>;
    readOnly: boolean;
    /** Guest/public links have no natural-person owner for /liked; hide thumbs only. */
    hideFeedback?: boolean;
    onOpenCitationPanel?: (payload: CitationReferencesDesktopPayload) => void;
    activeCitationMessageId?: string | null;
    alignActionsRight?: boolean;
}

/** Resource and business operations remain in the client boundary. */
export function ClientMessageFooter({ message, contentRef, readOnly, hideFeedback = false, onOpenCitationPanel, activeCitationMessageId, alignActionsRight = false }: ClientMessageFooterProps) {
    const localize = useLocalize();
    const raw = message.raw as unknown as ChatMessageType;
    const { conversationId = '' } = useParams();
    const id = message.sourceMessageId;
    const { referenceText, webContent } = splitMessageContent(message.text);
    if (message.kind === 'user' || message.kind === 'run') return null;
    if (message.kind === 'form' || message.kind === 'choice') return readOnly ? null : <TextToSpeechButton messageId={id ?? message.key} text={message.text} />;
    if (message.category === 'guide_word') return readOnly ? null : <TextToSpeechButton messageId={message.key} text={message.text} />;
    const citations = <CitationReferencesDrawer content={referenceText} webContent={webContent} citations={raw.citations} messageId={id}
            desktopMode={onOpenCitationPanel ? 'inline-panel' : 'overlay'}
            open={onOpenCitationPanel ? activeCitationMessageId === id : undefined}
            onDesktopOpen={onOpenCitationPanel} buttonClassName="ml-4" />;
    const buttons = <>
        {(readOnly || message.kind !== 'answer' || !id) && <div className="ml-auto opacity-0 group-hover:opacity-100 transition-opacity"><CopyMessageAction label={localize('com_ui_copy')} copiedLabel={localize('com_ui_copied')} onCopy={() => copyText(contentRef.current ?? message.text)} /></div>}
        {!readOnly && id && message.kind === 'answer' && <MessageButtons id={raw.id ?? id} data={raw.liked} text={message.text} hideFeedback={hideFeedback} onCopy={() => copyText(contentRef.current ?? message.text)}
            leading={raw.create_time && <span className="text-slate-400 text-sm">{formatStrTime(raw.create_time, localize('shared:app_chat.timestamp_format'))}</span>}>
            {conversationId && <ExportSelectionButton className="dsh-message-action" chatId={conversationId} messageId={id} />}
        </MessageButtons>}
    </>;
    if (!alignActionsRight || readOnly || message.kind !== 'answer') return <>{citations}{buttons}</>;
    return <div className="flex w-full flex-wrap items-center">
        {citations}
        <div className="ml-auto flex items-center">{buttons}</div>
    </div>;
}
