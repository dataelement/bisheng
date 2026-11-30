import { Button } from '@bisheng/ui';
import { messagesForPresentation } from '@bisheng/chat/core';
import type { ReactNode, RefObject } from 'react';
import AiChatInput from '~/components/Chat/AiChatInput';
import AiMessageBubble from '~/components/Chat/AiMessageBubble';
import { AdvisorHeading } from '~/components/zhgyl/AdvisorLanding';
import { BusinessProcessCard } from '~/components/zhgyl/BusinessProcessCard';
import { nativeAdvisorProgress, nativeAdvisorTurns } from '~/components/zhgyl/nativeAdvisorProgress';
import { businessAdvisors, type BusinessAdvisorScene } from '~/components/zhgyl/scenes';
import { useLocalize } from '~/hooks';
import '~/components/Chat/chat-surface.css';

export const ADVISOR_INPUT_FEATURES = { modelSelect: false, knowledgeBase: false, tools: false, fileUpload: false };

interface AdvisorConversationShellProps {
  scene: BusinessAdvisorScene;
  title?: string;
  actions: ReactNode;
  scrollRef?: RefObject<HTMLDivElement>;
  guide?: boolean;
  children?: ReactNode;
  composer: ReactNode;
}

export function AdvisorConversationShell({ scene, title, actions, scrollRef, guide, children, composer }: AdvisorConversationShellProps) {
  return <div className="dsh-chat-surface" data-testid="dsh-chat-surface" data-assistant-scene={scene} data-advisor-app-chat
    data-procurement-mode="true" data-scene-theme="light">
    <div className="dsh-chat-column relative h-full">
      <AdvisorHeading scene={scene} title={title} actions={actions} />
      <div ref={scrollRef} className="dsh-chat-message-scroll min-h-0 flex-1 overflow-y-auto">
        <div className="dsh-chat-content" data-advisor-guide={guide || undefined}>{children}</div>
      </div>
      <div className="dsh-chat-composer-seat">{composer}</div>
    </div>
  </div>;
}

/** Entry metadata is presentation only; permission and app detail still gate all execution. */
export function advisorEntryScene(value: unknown): BusinessAdvisorScene | undefined {
  const scene = value && typeof value === 'object' && 'advisorScene' in value ? value.advisorScene : undefined;
  return businessAdvisors.find(advisor => advisor.scene === scene)?.scene;
}

export function AdvisorConversationLoading({ scene, question = '' }: { scene: BusinessAdvisorScene; question?: string }) {
  const t = useLocalize();
  return <AdvisorConversationShell scene={scene}
    actions={<Button variant="text" color="default" disabled>{t('com_ui_chat_history')}</Button>}
    composer={<AiChatInput features={ADVISOR_INPUT_FEATURES} allowConfiguration={false} value="" sendDisabled onSend={() => false}
      onStop={() => undefined} onScrollToBottom={() => undefined} />}>
    {question && <AiMessageBubble message={{ messageId: 'advisor-entry', parentMessageId: '', conversationId: '',
      isCreatedByUser: true, sender: 'user', text: question }} knowledgeChatLayout />}
    {question ? <AdvisorEntryProgress scene={scene} /> :
      <div className="assistant-status" role="status">{t('zhgyl.ready')}</div>}
  </AdvisorConversationShell>;
}

export function AdvisorEntryProgress({ scene, unavailable = false }: { scene: BusinessAdvisorScene; unavailable?: boolean }) {
  const t = useLocalize();
  const rows = messagesForPresentation([{ category: 'question', isSend: true, message: '' },
    ...(unavailable ? [{ category: 'advisor_status', isSend: false, message: { status: 'failed' } }] : [])], { mode: 'assistant', sessionKey: 'advisor-entry' });
  const turn = nativeAdvisorTurns(rows)[0];
  return <BusinessProcessCard state={nativeAdvisorProgress(turn, scene, !unavailable, undefined, t)} live />;
}
