import { useCallback, useEffect, useRef, useState } from 'react';
import type { SelectedOrgKb } from '~/store/modeltype';
import { useActivate } from 'react-activation';
import type { SentComposerReference } from './Input/composerReferences';

/**
 * Module page to main chat handoff. A question typed into a module's ask bar — a
 * knowledge space, a channel article — is not answered in place any more: the bar parks
 * it here and routes to /c/new, and the chat view picks it up and sends it in a fresh
 * conversation. The exchange is then an ordinary conversation that shows up in the
 * workbench sidebar's 对话 list like any other, which is the point.
 *
 * What the question is ABOUT has to travel in a form the daily chat understands:
 *   - `space`       a knowledge space → mounted as the conversation's only knowledge source
 *   - `attachment`  anything the chat has no native handle for (an article) → uploaded as
 *                   a file on the first turn; the input sends once it has been parsed
 *
 * A module-level slot rather than router state: ChatView lives inside a KeepAlive cache,
 * where a re-activated tree does not reliably re-run its location-keyed effects, and the
 * slot can be read from both the location effect and the activation hook, whichever fires.
 */
export interface ChatAsk {
  text: string;
  /** Stable model ID chosen in the originating input. */
  modelId?: number;
  space?: { id: string; name: string; tag?: { id: number; name: string } };
  attachment?: File;
}

/** An ask whose attachment the chat input still has to upload before sending. */
export interface AttachmentAsk {
  /** Unique per ask — the input uses it to run each ask exactly once. */
  key: string;
  text: string;
  modelId?: number;
  manualOnly?: boolean;
  file: File;
}

/** The chat's knowledge selection as the store types it (`type` is a plain string there). */
type KbSelection = SelectedOrgKb;

let pendingAsk: ChatAsk | null = null;
let askSeq = 0;

function articleDraft(ask: ChatAsk, file: File): AttachmentAsk {
  return { key: `ask-${++askSeq}`, text: ask.text, modelId: ask.modelId, file };
}

export function parkChatAsk(ask: ChatAsk) {
  pendingAsk = ask;
}

interface UseChatAskHandoffParams {
  conversationId: string;
  /** Conversation currently bound to the send callback. */
  activeConversationId: string;
  /** Changes on every navigation — the usual wake-up call. */
  locationKey: string;
  draftIdentity?: string;
  selectedKbs: KbSelection[];
  setSelectedKbs: (next: KbSelection[]) => void;
  sendMessage: (text: string, files?: null, options?: { composerReferences: SentComposerReference[] }) => boolean | Promise<boolean>;
  /** Daily mode, model catalog and the fresh chat state are ready. */
  ready: boolean;
  models?: { id: string | number }[];
  selectedModelId: number;
  selectModel: (id: number, scope: 'draft') => boolean;
  onModelUnavailable: (ask: ChatAsk) => void;
  /** Runs as the ask is taken — the cached chat tab may still be in some other mode. */
  onTake?: () => void;
}

/**
 * ChatView side of the handoff. Returns the attachment ask (if any) for the landing
 * input to run, and the callback that retires it.
 */
export function useChatAskHandoff({
  conversationId,
  activeConversationId,
  locationKey,
  draftIdentity,
  selectedKbs,
  setSelectedKbs,
  sendMessage,
  ready,
  models,
  selectedModelId,
  selectModel,
  onModelUnavailable,
  onTake,
}: UseChatAskHandoffParams) {
  const [owner, setOwner] = useState(draftIdentity);
  const [claimedAsk, setMountedAsk] = useState<ChatAsk | null>(null);
  const mountedAsk = owner === draftIdentity ? claimedAsk : null;
  const submittedAskRef = useRef<ChatAsk | null>(null);
  const preparingAskRef = useRef<ChatAsk | null>(null);
  const [preparedAsk, setPreparedAsk] = useState<ChatAsk | null>(null);
  const [attachmentAsk, setAttachmentAsk] = useState<AttachmentAsk | null>(null);

  // A deferred attachment belongs only to the draft that claimed the question.
  useEffect(() => {
    if (owner === draftIdentity) return;
    setMountedAsk(null);
    setAttachmentAsk(null);
  }, [owner, draftIdentity]);

  const takePendingAsk = useCallback(() => {
    // A fresh conversation owns the imported question.
    if (!pendingAsk || conversationId !== 'new' || activeConversationId !== 'new') return;
    const ask = pendingAsk;
    pendingAsk = null;
    setOwner(draftIdentity);
    setAttachmentAsk(null);
    preparingAskRef.current = null;
    setPreparedAsk(null);
    onTake?.();
    setMountedAsk(ask);
  }, [conversationId, activeConversationId, draftIdentity, onTake]);

  useEffect(takePendingAsk, [takePendingAsk, locationKey]);
  useActivate(takePendingAsk);

  useEffect(() => {
    const ask = mountedAsk;
    if (!ask || submittedAskRef.current === ask) return;
    if (conversationId !== 'new' || activeConversationId !== 'new' || !ready) return;
    const returnDraft = () => {
      if (ask.attachment) setAttachmentAsk({ ...articleDraft(ask, ask.attachment), manualOnly: true });
      setMountedAsk(null);
      onModelUnavailable(ask);
    };
    if (preparingAskRef.current !== ask) {
      // Claim preparation before publishing to external stores: their synchronous
      // subscribers can flush this effect again during the same commit.
      preparingAskRef.current = ask;
      setSelectedKbs(ask.space
        ? [{ ...ask.space, type: 'space' }]
        : []);
      if (ask.modelId !== undefined && !selectModel(ask.modelId, 'draft')) {
        returnDraft();
        return;
      }
      // Preparation owns its render transition, including when both selections
      // already match and their setters preserve the existing state.
      setPreparedAsk(ask);
      return;
    }
    // A reentrant commit observes the claim and waits for preparation to finish.
    if (preparedAsk !== ask) return;
    // The catalog can change while the selection and knowledge scope settle.
    if (ask.modelId !== undefined && models && !models.some((model) => String(model.id) === String(ask.modelId))) {
      returnDraft();
      return;
    }
    if (ask.modelId !== undefined && selectedModelId !== ask.modelId) return;
    const mounted = ask.space
      ? selectedKbs.length === 1 && selectedKbs[0].type === 'space' && String(selectedKbs[0].id) === ask.space.id && selectedKbs[0].tag?.id === ask.space.tag?.id
      : selectedKbs.length === 0;
    if (!mounted) return;
    if (ask.attachment) {
      submittedAskRef.current = ask;
      setAttachmentAsk(articleDraft(ask, ask.attachment));
      setMountedAsk(null);
    } else {
      // Claimed before the (possibly async) send resolves so a re-run cannot send it
      // twice; a rejected send stays staged until the sender accepts it.
      submittedAskRef.current = ask;
      let sent: boolean | Promise<boolean>;
      if (ask.space) {
        const composerReferences: SentComposerReference[] = [{ kind: 'space', label: ask.space.name || ask.space.id, offset: 0 }];
        if (ask.space.tag) {
          composerReferences.push({ kind: 'space', label: `#${ask.space.tag.name}`, offset: 0, is_tag: true });
        }
        sent = sendMessage(ask.text, null, { composerReferences });
      } else {
        sent = sendMessage(ask.text);
      }
      void Promise.resolve(sent).then((accepted) => {
        if (submittedAskRef.current !== ask) return;
        if (accepted) setMountedAsk(null);
        else submittedAskRef.current = null;
      });
    }
  }, [mountedAsk, preparedAsk, conversationId, activeConversationId, ready, models, selectedModelId, selectModel, onModelUnavailable, selectedKbs, setSelectedKbs, sendMessage]);

  const retireAttachmentAsk = useCallback(() => setAttachmentAsk(null), []);

  // Read the parked ask during render, before the effect claims it. The next
  // render is covered by mountedAsk until sending is accepted. Attachment asks
  // keep the landing composer mounted because it owns their upload lifecycle.
  const incomingAsk = pendingAsk ?? mountedAsk;
  const isTextAskPending = conversationId === 'new' && !!incomingAsk && !incomingAsk.attachment;

  return { attachmentAsk: owner === draftIdentity ? attachmentAsk : null, retireAttachmentAsk, isTextAskPending };
}
