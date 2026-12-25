// @ts-strict-ignore
import { modelConfigRefresh, normalizeModelNames } from './modelConfig';
import type {
  QueryObserverResult,
  UseInfiniteQueryOptions,
  UseQueryOptions,
  UseQueryResult,
} from '@tanstack/react-query';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRecoilValue } from 'recoil';
import { getWorkbenchModelListApi } from '~/api';
import { inviteCode } from '~/api/linsight';
import type * as t from '~/types/chat';
import type { AssistantListParams, AssistantListResponse, ConversationListParams, ConversationListResponse, TCheckUserKeyResponse, TEndpointsConfig } from '~/types/chat';
import { QueryKeys, dataService, defaultAssistantsVersion, defaultOrderQuery } from '~/types/chat';
import store from '~/store';

export const useConversationsInfiniteQuery = (
  params?: ConversationListParams,
  config?: UseInfiniteQueryOptions<ConversationListResponse, unknown>,
) => {
  const queriesEnabled = useRecoilValue<boolean>(store.queriesEnabled);
  return useInfiniteQuery<ConversationListResponse, unknown>(
    params?.isArchived === true ? [QueryKeys.archivedConversations] : [QueryKeys.allConversations],
    ({ pageParam = '' }) =>
      dataService.listConversations({
        ...params,
        pageNumber: pageParam?.toString(),
        isArchived: params?.isArchived ?? false,
        tags: params?.tags || [],
      }),
    {
      getNextPageParam: (lastPage) => {
        const currentPageNumber = Number(lastPage.pageNumber);
        const totalPages = Number(lastPage.pages); // Convert totalPages to a number
        // If the current page number is less than total pages, return the next page number
        return currentPageNumber < totalPages ? currentPageNumber + 1 : undefined;
      },
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
      refetchOnMount: false,
      ...config,
      enabled: (config?.enabled ?? true) === true && queriesEnabled,
    },
  );
};

// 获取灵思剩余剩余使用次数
export const useGetUserLinsightCountQuery = (): UseQueryResult<t.TGetUserPromptCountResponse> => {
  return useQuery<t.TGetUserPromptCountResponse>({
    queryKey: [QueryKeys.getLinsightCount],
    queryFn: () => inviteCode(),
    select(data) {
      return data?.data;
    },
    enabled: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: false,
  });
};

// 获取工作台使用的模型列表
export const useGetWorkbenchModelsQuery = () => {
  return useQuery({
    queryKey: [QueryKeys.getWorkspaceModel],
    queryFn: () => getWorkbenchModelListApi(),
    select(data) {
      // The endpoint nests the config under resp_200 ({ data }) and, since F019,
      // an admin-scope envelope ({ data, inherited_from_root, fallback_blocked }),
      // so the real config sits at body.data.data. Unwrap to it, tolerating the
      // legacy single-layer shape. Reading one level too shallow left asr_model /
      // tts_model undefined, hiding the voice input even when a model was set.
      const envelope = data?.data;
      const cfg = envelope?.data ?? envelope;
      if (cfg) {
        if (cfg.models) cfg.models = normalizeModelNames(cfg.models);
        // Compatible with historical data
        if (!cfg.asr_model) cfg.asr_model = {};
        if (!cfg.tts_model) cfg.tts_model = {};
      }
      return cfg;
    },
    ...modelConfigRefresh,
  });
}