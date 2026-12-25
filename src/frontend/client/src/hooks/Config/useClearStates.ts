import { useCallback } from 'react';
import { clearLocalStorage } from '~/utils/localStorage';
import store from '~/store';

export default function useClearStates() {
  const clearConversations = store.useClearConvoState();

  return useCallback(
    async (skipFirst?: boolean) => {
      await clearConversations(skipFirst);
      clearLocalStorage(skipFirst);
    },
    [clearConversations],
  );
}
