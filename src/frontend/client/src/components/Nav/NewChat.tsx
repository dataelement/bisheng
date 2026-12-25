import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useSetRecoilState } from 'recoil';
import { v4 } from 'uuid';
import { taskModeState } from '~/store/linsight';
import type { TMessage } from '~/types/chat';
import { Constants, QueryKeys } from '~/types/chat';
import { useNewConvo } from '~/hooks';
import store from '~/store';

/** Same delay the 新建对话 button below uses for its second reset pass. */
const SECOND_PASS_DELAY_MS = 300;

/**
 * 新建对话 for entries that live outside the chat route (the workbench sidebar).
 * Mirrors the button below: reset the conversation, leave task mode, land on /c/new
 * and clear the cached message list — then repeat once, because the first pass alone
 * does not fully reset an open conversation. Lives here (not next to its caller)
 * because it needs recoil, which is frozen for new files.
 */
export function useStartNewChat(): (projectId?: string) => void {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const locationRef = useRef(location);
  locationRef.current = location;
  const { newConversation } = useNewConvo(0);
  const { conversation } = store.useCreateConversationAtom(0);
  const setTaskMode = useSetRecoilState(taskModeState);
  const timerRef = useRef<number | null>(null);

  // Latest values for the delayed second pass, which must not run a stale closure.
  const resetRef = useRef<(projectId: string | undefined, newChatKey: string) => void>(() => undefined);
  resetRef.current = (projectId, newChatKey) => {
    newConversation();
    setTaskMode(false);
    navigate(projectId ? `/c/new?projectId=${encodeURIComponent(projectId)}` : '/c/new', { state: { newChatKey } });
    queryClient.setQueryData<TMessage[]>(
      [QueryKeys.messages, conversation?.conversationId ?? Constants.NEW_CONVO],
      [],
    );
  };

  useEffect(
    () => () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    },
    [],
  );

  return useCallback((projectId?: string) => {
    // Both reset passes belong to one draft. A later explicit click mints a
    // different key, including when it selects the same project and URL again.
    const newChatKey = v4();
    resetRef.current(projectId, newChatKey);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      // A fast send or another navigation must not be reset by this old intent.
      const current = locationRef.current;
      if (current.pathname !== '/c/new' || new URLSearchParams(current.search).get('projectId') !== (projectId ?? null)) return;
      const state: unknown = current.state;
      if (!state || typeof state !== 'object' || !('newChatKey' in state) || state.newChatKey !== newChatKey) return;
      resetRef.current(projectId, newChatKey);
    }, SECOND_PASS_DELAY_MS);
  }, []);
}

/**
 * Opens a new conversation with deep research turned on. Replaces the current
 * history entry: the old task-mode landing (`/linsight/new`) sends its visitors
 * here (F004, decision 11). Lives here because it needs recoil (frozen for new files).
 */
export function useOpenDeepResearchChat(): () => void {
  const navigate = useNavigate();
  const { newConversation } = useNewConvo(0);
  const setTaskMode = useSetRecoilState(taskModeState);
  return useCallback(() => {
    newConversation();
    setTaskMode(true);
    navigate('/c/new', { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- newConversation identity is not a trigger
  }, [navigate, setTaskMode]);
}
