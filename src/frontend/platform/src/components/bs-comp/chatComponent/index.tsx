// @ts-strict-ignore
import '@bisheng/chat/conversation.css';
import { SuggestedQuestions } from '@bisheng/chat';
import { messagesForPresentation } from '@bisheng/chat/core';
import { AssistantWelcome } from '@bisheng/chat/steps';
import { useEffect } from 'react';
import { PlatformChatMarkdown } from '../appChat/PlatformChatMarkdown';
import ChatInput from './ChatInput';
import { useMessageStore } from './messageStore';
import { PreviewMessages } from './PreviewMessages';

const QUESTIONS = { list: 'chat-welcome-examples-list', item: 'chat-welcome-example' };

/** The assistant debug conversation: the layout of the assistant page people use, inside the editor. */
export default function ChatComponent({
    logo = null,
    /** Shown in the opening when the assistant has no opening message. */
    intro = '',
    questions = [],
    wsUrl,
    onBeforSend,
    chat,
    composerAttachments,
    composerNotice = undefined,
    composerGuard = undefined,
}) {
    const { chatId, messages, hisMessages, inputLocked, roundRunning, showGuideQuestion, setShowGuideQuestion, eventTarget } = useMessageStore();
    const questionKey = questions.join('\n');
    useEffect(() => { setShowGuideQuestion(!!questionKey); }, [chatId, questionKey, setShowGuideQuestion]);

    // A round starts on an empty conversation, so its "configuration updated" divider separates nothing here.
    const rows = messagesForPresentation([...hisMessages, ...messages], { mode: 'assistant', sessionKey: chatId })
        .filter(message => message.category !== 'divider');
    const showWelcome = rows.every(message => message.category === 'guide');
    const greeting = rows[0]?.text;

    return <div className="dsh-chat-surface app-chat-surface relative">
        <div className="dsh-chat-column relative">
            {/* The composer keeps its place in this list in both layouts, so its
                connection, draft and attachments survive the first message. */}
            <div className={showWelcome ? 'app-chat-landing' : 'flex min-h-0 flex-1 flex-col'}>
                {showWelcome
                    ? <AssistantWelcome name={chat?.name ?? ''} logo={logo} greeting={greeting?.trim() ? greeting : intro}
                        renderMarkdown={content => <PlatformChatMarkdown content={content} />} />
                    : <div className="relative min-h-0 w-full flex-1">
                        <PreviewMessages sessionKey={chatId} messages={rows} catalog={chat} running={roundRunning} />
                    </div>}
                <ChatInput wsUrl={wsUrl} onBeforSend={onBeforSend} composerAttachments={composerAttachments}
                    composerNotice={composerNotice} composerGuard={composerGuard} />
                {showWelcome && showGuideQuestion && !inputLocked && questions.length > 0 && <div className="chat-welcome-examples app-chat-questions">
                    <SuggestedQuestions questions={questions} canExecute appearance={QUESTIONS}
                        onSelect={word => { setShowGuideQuestion(false); eventTarget.dispatchEvent(new CustomEvent('userResendMsgEvent', { detail: { send: true, message: word } })); }} />
                </div>}
            </div>
        </div>
    </div>;
}
