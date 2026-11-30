import { Button } from '@bisheng/ui';
import { messagesForPresentation } from '@bisheng/chat/core';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import type { RunningStatus } from '~/@types/chat';
import type { ChatMessage } from '~/api/chatApi';
import AiChatInput from '~/components/Chat/AiChatInput';
import AiMessageBubble from '~/components/Chat/AiMessageBubble';
import type { CitationReferencesDesktopPayload } from '~/components/Chat/Messages/Content/CitationReferencesDrawer';
import { MobileAppHistoryDropdown } from '~/components/Nav/MobileAppHistoryDropdown';
import { AdvisorOpening } from '~/components/zhgyl/AdvisorLanding';
import { BusinessProcessCard } from '~/components/zhgyl/BusinessProcessCard';
import { nativeAdvisorAnswer, nativeAdvisorProgress, nativeAdvisorProgressFrames, nativeAdvisorTurns } from '~/components/zhgyl/nativeAdvisorProgress';
import { historicalProcess } from '~/components/zhgyl/processPresentation';
import type { BusinessAdvisorScene } from '~/components/zhgyl/scenes';
import { useAdvisorPresentation } from '~/components/zhgyl/useAdvisorPresentation';
import { useLocalize } from '~/hooks';
import { useAreaText } from './useAreaText';
import { useAdvisorProgressPlayback } from './useAdvisorProgressPlayback';
import { useMessage } from './useMessages';
import { ADVISOR_INPUT_FEATURES, AdvisorConversationShell, AdvisorEntryProgress } from './AdvisorConversationShell';
import '~/components/Chat/chat-surface.css';

interface AdvisorAppConversationProps {
  chatId: string;
  scene: BusinessAdvisorScene;
  title: string;
  initialQuestion?: string;
  socketReady: boolean;
  active: RunningStatus | null;
  citationPanel?: ReactNode;
  onOpenCitationPanel?: (payload: CitationReferencesDesktopPayload) => void;
  activeCitationMessageId?: string | null;
  catalog?: unknown;
}

// Render authorized application messages using the original workbench conversation components.
export function AdvisorAppConversation({
  chatId, scene, title, initialQuestion, socketReady, active, citationPanel, onOpenCitationPanel, activeCitationMessageId, catalog,
}: AdvisorAppConversationProps) {
  const t = useLocalize();
  const location = useLocation();
  const navigate = useNavigate();
  const { handleSendClick, handleStopClick } = useAreaText();
  const { messages, messageScrollRef } = useMessage('');
  const [draft, setDraft] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const submittedAfter = useRef<string | null>();
  const consumed = useRef(false);
  const entryQuestion = useRef(initialQuestion);
  useAdvisorPresentation(scene, messageScrollRef, chatId);

  const turns = useMemo(() => nativeAdvisorTurns(messagesForPresentation(messages, { mode: 'assistant', sessionKey: chatId })), [messages, chatId]);
  function bubbleMessage(message: ReturnType<typeof messagesForPresentation>[number]): ChatMessage {
    return {
        messageId: message.sourceMessageId ?? message.key,
        parentMessageId: message.parentMessageId ?? '',
        conversationId: chatId,
        sender: message.kind === 'user' ? 'user' : 'assistant',
        isCreatedByUser: message.kind === 'user',
        text: message.kind === 'answer' ? nativeAdvisorAnswer(message.text) : message.text,
        category: message.category,
        createdAt: typeof message.raw.create_time === 'string' ? message.raw.create_time : undefined,
        citations: message.raw.citations as ChatMessage['citations'],
        files: message.files.map(file => ({ ...file.raw, name: file.name, file_url: file.url, file_id: file.id })),
        liked: typeof message.raw.liked === 'number' ? message.raw.liked : undefined,
      };
  }
  const unavailable = Boolean(active?.error?.code);
  const ready = !!active && !active.inputForm && !active.inputDisabled && !unavailable;
  const isRunning = Boolean(active?.running);
  const latestTurn = turns.at(-1);
  const pendingAfter = submittedAfter.current;
  const playingTurn = pendingAfter !== undefined && latestTurn?.key !== pendingAfter ? latestTurn : undefined;
  const frames = useMemo(() => playingTurn ? nativeAdvisorProgressFrames(playingTurn, scene, isRunning, catalog, t) : [],
    [playingTurn, scene, isRunning, catalog, t]);
  const playback = useAdvisorProgressPlayback(playingTurn?.key, frames);
  const revealing = pendingAfter !== undefined && !playback.settled;
  useEffect(() => {
    if (playback.settled && !isRunning && submittedAfter.current === pendingAfter) submittedAfter.current = undefined;
  }, [playback.settled, isRunning, pendingAfter]);
  const awaitingEntry = turns.length === 0 && !!entryQuestion.current;
  const showGuide = turns.length === 0 && !isRunning && !awaitingEntry;

  function consumeQuestion() {
    if (!initialQuestion || consumed.current) return;
    consumed.current = true;
    navigate(location.pathname + location.search + location.hash, { replace: true, state: null });
  }

  useEffect(() => {
    if (!initialQuestion || !socketReady || !ready || consumed.current) return;
    handleSend(initialQuestion);
  });

  function handleSend(text: string) {
    if (!ready || isRunning || revealing) return false;
    // The native store can commit a batched reply before a local state update.
    submittedAfter.current = latestTurn?.key ?? null;
    consumeQuestion();
    handleSendClick(text);
    return true;
  }

  const historyAction = <Button variant="text" color="default" onClick={() => setHistoryOpen(open => !open)}
    aria-expanded={historyOpen}>{t('com_ui_chat_history')}</Button>;

  return (
    <>
      <AdvisorConversationShell scene={scene} title={title} actions={historyAction} scrollRef={messageScrollRef} guide={showGuide}
        composer={<AiChatInput
          features={ADVISOR_INPUT_FEATURES}
          allowConfiguration={false}
          elevated={showGuide}
          isStreaming={isRunning}
          sendDisabled={!ready || revealing || Boolean(initialQuestion && !socketReady && !consumed.current)}
          value={draft}
          onChange={value => { consumeQuestion(); setDraft(value); }}
          onSend={handleSend}
          onStop={handleStopClick}
          onScrollToBottom={() => {
            const pane = messageScrollRef.current;
            if (pane) pane.scrollTop = pane.scrollHeight;
          }}
        />}>
            {showGuide && <div className="assistant-chat-intro">
              <AdvisorOpening scene={scene} ready={ready} error={unavailable}
                onRetry={() => navigate(0)} onStarterClick={setDraft} />
            </div>}
            {awaitingEntry && <>
              <AiMessageBubble message={{ messageId: 'advisor-entry', parentMessageId: '', conversationId: chatId,
                isCreatedByUser: true, sender: 'user', text: entryQuestion.current || '' }} knowledgeChatLayout />
              <AdvisorEntryProgress scene={scene} unavailable={unavailable} />
              {unavailable && <div className="assistant-status" role="alert">{t('zhgyl.unavailable')}<Button variant="text" onClick={() => navigate(0)}>{t('zhgyl.retry')}</Button></div>}
            </>}
            {turns.map((turn, index) => {
              const latest = index === turns.length - 1;
              const playing = turn === playingTurn;
              const progress = playing && playback.state ? playback.state : nativeAdvisorProgress(turn, scene, latest && isRunning, catalog, t);
              const record = !turn.question.sourceMessageId?.startsWith('u-') && progress.finished ? progress.finalPayload : undefined;
              return <div key={turn.key} data-advisor-turn={turn.key}>
                <AiMessageBubble message={bubbleMessage(turn.question)} knowledgeChatLayout />
                <BusinessProcessCard state={record ? historicalProcess(record) : progress} live={!record} />
                {(!playing || playback.settled) && turn.messages.filter(message => message.kind === 'answer' && (nativeAdvisorAnswer(message.text).trim() || message.files.length))
                  .map(message => <AiMessageBubble key={message.key} message={bubbleMessage(message)} knowledgeChatLayout
                    isLatest={latest} isStreaming={latest && isRunning && !message.final}
                    onOpenCitationPanel={onOpenCitationPanel} activeCitationMessageId={activeCitationMessageId} />)}
              </div>;
            })}
      </AdvisorConversationShell>
      {historyOpen && <MobileAppHistoryDropdown open onClose={() => setHistoryOpen(false)} />}
      {citationPanel}
    </>
  );
}
