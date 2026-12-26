// @ts-strict-ignore
import { PlatformConversationMessages } from '@/components/bs-comp/appChat/PlatformConversationMessages';
import { useRef } from 'react';
import { useConversationScroll } from '@bisheng/chat';
import { messagesForPresentation } from '@bisheng/chat/core';
import { useMessageStore } from './messageStore';

/** Stored assistant conversations on the log and annotation pages. */
export default function MessagePanne({ mark = false, showFeedback = false, logo, useName, guideWord, loadMore,chat, version = undefined,onMarkClick = undefined }) {
    const { chatId, messages, hisMessages, running, historyEnd } = useMessageStore()

    const messagesRef = useRef<HTMLDivElement>(null);
    useConversationScroll({ scrollRef: messagesRef, sessionKey: chatId,
        messages: messagesForPresentation(messages, { mode: 'assistant', sessionKey: chatId }),
        canLoadOlder: typeof loadMore === 'function' && !running && !historyEnd, onLoadOlder: () => loadMore?.() });

    const messagesList = [...hisMessages, ...messages]
    return <div id="message-panne" data-testid="chat-message-list" ref={messagesRef} className="h-full overflow-y-auto scrollbar-hide pt-12 pb-60">
        <PlatformConversationMessages mode="assistant" sessionKey={chatId}
            messages={guideWord ? [{ category: 'guide_word', message: guideWord }, ...messagesList] : messagesList}
            canExecute={false} canAnnotate={mark} showFeedback={showFeedback} logo={logo} title={chat?.name ?? ''} runCatalog={chat} userName={useName} version={version} onMarkClick={onMarkClick} />
    </div>;
}
