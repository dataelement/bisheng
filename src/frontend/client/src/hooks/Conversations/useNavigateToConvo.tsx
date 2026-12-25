import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import type { TConversation } from '~/types/chat';
import { Constants, QueryKeys } from '~/types/chat';
import store from '~/store';
import { logger } from '~/utils';

/** The conversation list adds the app fields, which the shared type does not declare. */
type ListedConversation = TConversation & { flowId?: string; flowType?: number };

const useNavigateToConvo = (index = 0) => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const clearAllConversations = store.useClearConvoState();
  const { setConversation } = store.useCreateConversationAtom(index);

  const navigateToConvo = (conversation?: ListedConversation | null, invalidateMessages = false) => {
    if (!conversation) {
      logger.warn('conversation', 'Conversation not provided to `navigateToConvo`');
      return;
    }
    const { conversationId, flowId, flowType } = conversation;
    if (invalidateMessages && conversationId) {
      queryClient.setQueryData([QueryKeys.messages, Constants.NEW_CONVO], []);
      queryClient.invalidateQueries([QueryKeys.messages, conversationId]);
    }

    clearAllConversations(true);
    setConversation({ ...conversation });
    if (flowType === 20) {
      // Deep research task
      navigate(`/linsight/${conversationId}`);
    } else if (flowType === 1 || flowType === 5 || flowType === 10) {
      navigate(`/chat/${conversationId}/${flowId}/${flowType}`);
    } else {
      navigate(`/c/${conversationId ?? Constants.NEW_CONVO}`);
    }
  };

  return { navigateToConvo };
};

export default useNavigateToConvo;
