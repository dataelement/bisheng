import { CopyMessageAction, useConversationScroll } from '@bisheng/chat';
import { asRecord, createRunLabels, parsePayload, splitMessageContent, type ChatMessage } from '@bisheng/chat/core';
import { DataAnswer, useStableDataCalls } from '@bisheng/chat/data-answer';
import { buildTurnItems, ChatHostProvider, ConversationRows, type ChatHost } from '@bisheng/chat/steps';
import { useRef, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import ResouceModal from '@/pages/ChatAppPage/components/ResouceModal';
import { copyText } from '@/utils';
import { AssistantRuntimeAttachments } from '../appChat/AssistantRuntimeAttachments';
import { PlatformChatMarkdown } from '../appChat/PlatformChatMarkdown';
import { PlatformVoiceAction } from '../appChat/PlatformVoiceAction';
import CitationReferencesDrawer from './CitationReferencesDrawer';
import { normalizeCitationItems } from './citationUtils';
import SourceEntry from './SourceEntry';

interface PreviewMessagesProps {
    sessionKey: string;
    messages: ChatMessage[];
    /** The assistant's detail, which names its tools and knowledge bases. */
    catalog: unknown;
    /** A question was sent and its round is not over. */
    running: boolean;
}

const citationsOf = (message: ChatMessage) =>
    normalizeCitationItems(message.raw)?.map(detail => ({ ...detail, type: detail.type ?? '' }));

/** The debug conversation, drawn by the same rows as the assistant page people use. */
export function PreviewMessages({ sessionKey, messages, catalog, running }: PreviewMessagesProps) {
    const { t, i18n } = useTranslation(['bs', 'shared']);
    const localize = (key: string, options?: Record<string, unknown>) => String(t(key, options));
    const scrollRef = useRef<HTMLDivElement>(null);
    const sourceRef = useRef<{ openModal: (value: { chatId: string; messageId?: string; message: string }) => void }>(null);
    // A debug conversation starts empty and is never paged.
    useConversationScroll({ scrollRef, sessionKey, messages, canLoadOlder: false, onLoadOlder: () => undefined });

    const answerCalls = useStableDataCalls(messages);
    const items = buildTurnItems(messages, { catalog, labels: createRunLabels(localize), running, groupRuns: true });
    const last = items[items.length - 1];
    const host: ChatHost = { localize, language: i18n.language, copyText };

    const footer = (message: ChatMessage, contentRef: RefObject<HTMLDivElement>) => {
        if (message.kind === 'user') return null;
        const id = message.sourceMessageId;
        const { referenceText, webContent } = splitMessageContent(message.text);
        const voice = <PlatformVoiceAction id={id ?? message.key} text={referenceText} />;
        return <div className="dsh-message-actions flex flex-wrap items-center empty:hidden">
            {message.kind === 'answer' && message.category !== 'guide' && <>
                <CitationReferencesDrawer content={referenceText} webContent={webContent} citations={citationsOf(message)} allowRemoteCitationResolve />
                <SourceEntry extra={asRecord(parsePayload(message.raw.extra))} end={message.final} source={message.raw.source}
                    className="empty:hidden" onSource={() => sourceRef.current?.openModal({ chatId: sessionKey, messageId: id, message: referenceText })} />
                <CopyMessageAction label={t('shared:app_chat.copy')} copiedLabel={t('shared:app_chat.copied')}
                    onCopy={() => copyText(contentRef.current ?? referenceText)} />
            </>}
            {voice}
        </div>;
    };

    return <div id="message-panne" data-testid="chat-message-list" ref={scrollRef} className="dsh-chat-message-scroll h-full overflow-y-auto">
        <ChatHostProvider value={host}>
            <div className="dsh-chat-content">
                <ConversationRows items={items} waiting={running && last?.type === 'message' && last.message.kind === 'user'}
                    slots={{
                        content: (text, message) => <DataAnswer content={text} calls={answerCalls(message.key)} streaming={!message.final}>
                            {extras => <PlatformChatMarkdown content={text} citations={citationsOf(message)} webContent={splitMessageContent(message.text).webContent} {...extras} />}
                        </DataAnswer>,
                        attachments: message => message.files?.length ? <div className="mb-2 mt-1 min-w-0 max-w-full"><AssistantRuntimeAttachments files={message.files} /></div> : null,
                        footer,
                    }}
                    renderOther={message => <p className="py-4 text-center text-caption text-text-3">{message.text}</p>} />
            </div>
        </ChatHostProvider>
        <ResouceModal ref={sourceRef} />
    </div>;
}
