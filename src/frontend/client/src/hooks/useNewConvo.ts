import { useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { mainTextareaId } from '~/common';
import useLocalize from '~/hooks/useLocalize';
import store from '~/store';
import { Constants } from '~/types/chat';

const useNewConvo = (index = 0) => {
  const navigate = useNavigate();
  const localize = useLocalize();
  const clearAllConversations = store.useClearConvoState();
  const { setConversation } = store.useCreateConversationAtom(index);
  const timeoutIdRef = useRef<NodeJS.Timeout>();

  const newConversation = useCallback(() => {
    clearAllConversations(true);
    setConversation({
      conversationId: Constants.NEW_CONVO as string,
      title: localize('com_ui_new_chat'),
      endpoint: null,
      createdAt: '',
      updatedAt: '',
    });
    navigate(`/c/${Constants.NEW_CONVO}`);

    clearTimeout(timeoutIdRef.current);
    timeoutIdRef.current = setTimeout(() => {
      document.getElementById(mainTextareaId)?.focus();
    }, 150);
  }, [clearAllConversations, localize, navigate, setConversation]);

  return { newConversation };
};

export default useNewConvo;
