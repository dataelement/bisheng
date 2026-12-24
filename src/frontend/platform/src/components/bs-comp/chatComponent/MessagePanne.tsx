// @ts-strict-ignore
import { PlatformConversationMessages } from '@/components/bs-comp/appChat/PlatformConversationMessages';
import { useEffect, useRef } from 'react';
import { SuggestedQuestions, useConversationScroll } from '@bisheng/chat';
import { messagesForPresentation } from '@bisheng/chat/core';
import { useMessageStore } from './messageStore';

export default function MessagePanne({ canExecute = false, mark = false, showFeedback = false, logo, useName, guideWord, questions = [], loadMore,chat, version,onMarkClick = undefined, intro = undefined }) {
    const { chatId, messages, hisMessages, running, historyEnd, inputLocked, showGuideQuestion, setShowGuideQuestion, eventTarget } = useMessageStore()

    const questionKey = questions.join("\n");
    useEffect(() => { setShowGuideQuestion(!!questionKey); }, [chatId, questionKey, setShowGuideQuestion]);

    const messagesRef = useRef<HTMLDivElement>(null);
    useConversationScroll({ scrollRef: messagesRef, sessionKey: chatId,
        messages: messagesForPresentation(messages, { mode: 'assistant', sessionKey: chatId }),
        canLoadOlder: typeof loadMore === 'function' && !running && !historyEnd, onLoadOlder: () => loadMore?.() });

    const messagesList = [...hisMessages, ...messages]
    // The "configuration updated" divider is not conversation content.
    const isEmpty = !guideWord && messagesList.every(message => message.category === 'divider')
    return <div id="message-panne" data-testid="chat-message-list" ref={messagesRef} className="h-full overflow-y-auto scrollbar-hide pt-12 pb-60">
        {isEmpty && intro}
        <PlatformConversationMessages mode="assistant" sessionKey={chatId}
            messages={guideWord ? [{ category: 'guide_word', message: guideWord }, ...messagesList] : messagesList}
            canExecute={canExecute} canAnnotate={mark} showFeedback={showFeedback} logo={logo} title={chat?.name ?? ''} runCatalog={chat} userName={useName} version={version} onMarkClick={onMarkClick} />
        {/* The chips indent past a message avatar; under the intro there is none. */}
        <div className={isEmpty && intro ? '-ml-8' : undefined}>
        <SuggestedQuestions questions={questions} canExecute={canExecute && !inputLocked && showGuideQuestion}
            onSelect={word => { setShowGuideQuestion(false); eventTarget.dispatchEvent(new CustomEvent('userResendMsgEvent', { detail: { send: true, message: word } })); }} />
        </div>
    </div>;
}
