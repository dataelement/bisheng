// @ts-strict-ignore
import type { UseMutationResult } from '@tanstack/react-query';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import type * as t from '~/types/chat';
import { QueryKeys, dataService } from '~/types/chat';
import { deleteConversation, updateConversation } from '~/utils';
import { normalizeData } from '~/utils/collection';
import { useConversationsInfiniteQuery } from './queries';

export const useUpdateConversationMutation = (
  id: string,
): UseMutationResult<
  t.TUpdateConversationResponse,
  unknown,
  t.TUpdateConversationRequest,
  unknown
> => {
  const queryClient = useQueryClient();
  return useMutation(
    (payload: t.TUpdateConversationRequest) => dataService.updateConversation(payload),
    {
      onSuccess: (updatedConvo, payload) => {
        const convo = {
          ...payload,
          "_id": "67f7b0911047906c64090ac9",
          "user": "",
          "__v": 0,
          "createdAt": "2025-04-10T11:50:41.882Z",
          "endpoint": "Deepseek",
          "endpointType": "custom",
          "expiredAt": null,
          "files": [],
          "isArchived": false,
          "messages": [
            "67f7b0911047906c64090ac8",
            "67f7b0951047906c64090aca",
            "67f7cf011047906c64090ad3",
            "67f7cf091047906c64090ad4",
            "67f7cf0e1047906c64090ad5",
            "67f7cfea1047906c64090ad8",
            "67f7cff01047906c64090ad9"
          ],
          "model": "deepseek-chat",
          "resendFiles": true,
          "tags": [],
          "updatedAt": "2025-04-11T06:15:00.445Z"
        }
        queryClient.setQueryData([QueryKeys.conversation, id], convo);
        queryClient.setQueryData<t.ConversationData>([QueryKeys.allConversations], (convoData) => {
          if (!convoData) {
            return convoData;
          }
          return updateConversation(convoData, convo);
        });
      },
    },
  );
};

export const useDeleteConversationMutation = (
  options?: t.DeleteConversationOptions,
): UseMutationResult<
  t.TDeleteConversationResponse,
  unknown,
  t.TDeleteConversationRequest,
  unknown
> => {
  const queryClient = useQueryClient();
  const { refetch } = useConversationsInfiniteQuery();
  const { onSuccess, ..._options } = options || {};
  return useMutation(
    (payload: t.TDeleteConversationRequest) => dataService.deleteConversation(payload),
    {
      onSuccess: (_data, vars, context) => {
        const conversationId = vars.conversationId ?? '';
        if (!conversationId) {
          return;
        }

        const handleDelete = (convoData: t.ConversationData | undefined) => {
          if (!convoData) {
            return convoData;
          }
          return normalizeData(
            deleteConversation(convoData, conversationId),
            'conversations',
            Number(convoData.pages[0].pageSize),
          );
        };

        queryClient.setQueryData([QueryKeys.conversation, conversationId], null);
        queryClient.setQueryData<t.ConversationData>([QueryKeys.allConversations], handleDelete);
        queryClient.setQueryData<t.ConversationData>(
          [QueryKeys.archivedConversations],
          handleDelete,
        );
        const current = queryClient.getQueryData<t.ConversationData>([QueryKeys.allConversations]);
        refetch({ refetchPage: (page, index) => index === (current?.pages.length ?? 1) - 1 });
        onSuccess?.(_data, vars, context);
      },
      ..._options,
    },
  );
};

/**
 * Hook for resending verficiation email
 */
export const useResendVerificationEmail = (
  options?: t.ResendVerifcationOptions,
): UseMutationResult<t.VerifyEmailResponse, unknown, t.TResendVerificationEmail, unknown> => {
  return useMutation({
    mutationFn: (variables: t.TResendVerificationEmail) =>
      dataService.resendVerificationEmail(variables),
    ...(options || {}),
  });
};
