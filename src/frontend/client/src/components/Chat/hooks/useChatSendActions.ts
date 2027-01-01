/**
 * Send entries of the conversation page: the composer's send, the send of the
 * question card of a waiting run, and the retry of a failed deep-research
 * turn (F004).
 */
import { useCallback, type MutableRefObject } from "react";
import { isRunActive, isRunAwaitingAnswer } from "~/hooks/unifiedRun";
import { useRunStore } from "~/store/runStore";
import type { SentComposerReference } from "../Input/composerReferences";
import type { ChatMessage } from "~/api/chatApi";

type SendMessage = (
  text: string,
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- attachment rows keep the composer's legacy loose shape
  files?: any[] | null,
  opts?: { taskMode?: boolean; composerReferences?: SentComposerReference[]; historyMessages?: ChatMessage[] },
) => Promise<boolean | void>;

export interface EditMessageResult {
  ok: boolean;
  error?: string;
  inviteBlocked?: boolean;
}

export interface UseChatSendActionsOptions {
  /** The composer's deep-research toggle. */
  taskMode: boolean;
  /** The user's role may use deep research. */
  canUseTaskMode: boolean;
  /** Conversation on screen (`"new"` for a draft); key of the run store. */
  conversationId: string;
  sendMessage: SendMessage;
  /** Delete a persisted user message and later rows; resolves to the kept rows. */
  rewindMessage: (messageId: string) => Promise<ChatMessage[] | null>;
  /** Invite-quota gate of a new deep-research request; false = do not send. */
  allowInviteSend: () => boolean;
  composerIdentity: string;
  composerIdentityRef: MutableRefObject<string>;
  setInputText: (text: string) => void;
}

export function useChatSendActions({
  taskMode,
  canUseTaskMode,
  conversationId,
  sendMessage,
  rewindMessage,
  allowInviteSend,
  composerIdentity,
  composerIdentityRef,
  setInputText,
}: UseChatSendActionsOptions) {
  /**
   * Send one message with the gates of the composer: the deep-research toggle
   * and the invite quota of a new deep-research request. Leaves the draft alone.
   */
  const sendGated = useCallback(
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- see SendMessage
    async (text: string, files?: any[] | null, composerReferences?: SentComposerReference[]) => {
      const isTaskTurn = taskMode && canUseTaskMode;
      // F004: an answer to the question a run waits on continues that run. It
      // is not a new deep-research request, so the invite quota is not asked.
      const answering = isRunAwaitingAnswer(useRunStore.getState().conversations[conversationId]?.run);
      if (isTaskTurn && !answering && !allowInviteSend()) return false;
      return sendMessage(text, files, { taskMode: isTaskTurn, ...(composerReferences?.length ? { composerReferences } : {}) });
    },
    [taskMode, canUseTaskMode, conversationId, sendMessage, allowInviteSend],
  );

  /** The composer's send: clears the composer's draft when the message is accepted. */
  const handleSend = useCallback(
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- see SendMessage
    async (text: string, files?: any[] | null, composerReferences?: SentComposerReference[]) => {
      // Capture the turn's resources before resetting its composer draft. A
      // `false` result (e.g. the department is full) keeps the draft so the
      // user can send again once a slot frees up.
      const sendingIdentity = composerIdentity;
      const accepted = await sendGated(text, files, composerReferences);
      if (accepted && composerIdentityRef.current === sendingIdentity) setInputText("");
      return accepted;
    },
    [sendGated, composerIdentity, composerIdentityRef, setInputText],
  );

  /**
   * The send of the question card of a waiting run. The answer comes from the
   * card, not from the composer, so the composer's draft stays as typed.
   */
  const handleSendAnswer = useCallback((text: string) => sendGated(text, null), [sendGated]);

  /**
   * F004: retry a failed deep-research turn. The turn's question is sent again
   * as a new deep-research message with the composer's current model, skills,
   * tools and knowledge selection; the composer's draft is left alone. Not sent
   * while a run of the conversation is in progress (the message would steer
   * that run instead of starting a new one).
   */
  const handleRetryTaskTurn = useCallback(
    async (question: string): Promise<boolean> => {
      const text = question.trim();
      if (!canUseTaskMode || !text) return false;
      if (isRunActive(useRunStore.getState().conversations[conversationId]?.run)) return false;
      if (!allowInviteSend()) return false;
      const accepted = await sendMessage(text, null, { taskMode: true });
      return accepted !== false;
    },
    [canUseTaskMode, conversationId, sendMessage, allowInviteSend],
  );

  /**
   * Edit an old user message: rewind the conversation to before it, then send
   * the changed text as a new turn under the same gates as the composer.
   */
  const handleEditMessage = useCallback(
    async (messageId: string, text: string): Promise<EditMessageResult> => {
      const question = text.trim();
      if (!question) return { ok: false };
      if (isRunActive(useRunStore.getState().conversations[conversationId]?.run)) return { ok: false };
      const isTaskTurn = taskMode && canUseTaskMode;
      if (isTaskTurn && !allowInviteSend()) return { ok: false, inviteBlocked: true };
      let remaining: ChatMessage[] | null;
      try {
        remaining = await rewindMessage(messageId);
      } catch (error) {
        return { ok: false, error: error instanceof Error ? error.message : undefined };
      }
      if (remaining === null) return { ok: false };
      const accepted = await sendMessage(question, null, { taskMode: isTaskTurn, historyMessages: remaining });
      return accepted ? { ok: true } : { ok: false };
    },
    [taskMode, canUseTaskMode, conversationId, sendMessage, rewindMessage, allowInviteSend],
  );

  return { handleSend, handleSendAnswer, handleRetryTaskTurn, handleEditMessage };
}
