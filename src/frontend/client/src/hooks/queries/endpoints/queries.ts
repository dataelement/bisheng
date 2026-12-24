import type { QueryObserverResult, UseQueryOptions } from '@tanstack/react-query';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useRecoilValue } from 'recoil';
import { getKnowledgeStatusApi } from '~/api';
import { BsConfig, QueryKeys, TEndpointsConfig, TStartupConfig, dataService } from '~/types/chat';
import store from '~/store';
import { modelConfigRefresh, normalizeModelNames } from '../modelConfig';

const externalUrlRE = /^(?:https?:|data:|blob:|\/\/)/i;

function getAppBaseUrl() {
  return (__APP_ENV__.BASE_URL || '').replace(/\/$/, '');
}

function withAppBaseUrl(url?: string) {
  if (!url) return '';
  if (externalUrlRE.test(url)) return url;

  const baseUrl = getAppBaseUrl();
  if (!baseUrl || url.startsWith(`${baseUrl}/`)) return url;
  return url.startsWith('/') ? `${baseUrl}${url}` : `${baseUrl}/${url}`;
}

export const useGetEndpointsQuery = <TData = TEndpointsConfig>(
  config?: UseQueryOptions<TEndpointsConfig, unknown, TData>,
): QueryObserverResult<TData> => {
  const queriesEnabled = useRecoilValue<boolean>(store.queriesEnabled);
  return useQuery<TEndpointsConfig, unknown, TData>(
    [QueryKeys.endpoints],
    () => dataService.getAIEndpoints(),
    {
      staleTime: Infinity,
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
      refetchOnMount: false,
      ...config,
      enabled: (config?.enabled ?? true) === true && queriesEnabled,
    },
  );
};

export const useGetStartupConfig = (
  config?: UseQueryOptions<TStartupConfig>,
): QueryObserverResult<TStartupConfig> => {
  const queriesEnabled = useRecoilValue<boolean>(store.queriesEnabled);
  return useQuery<TStartupConfig>(
    [QueryKeys.startupConfig],
    () => dataService.getStartupConfig(),
    {
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
      refetchOnMount: false,
      ...config,
      enabled: (config?.enabled ?? true) === true && queriesEnabled,
    },
  );
};


export const useGetBsConfig = (
  config?: UseQueryOptions<BsConfig>,
): QueryObserverResult<BsConfig> => {
  const queriesEnabled = useRecoilValue<boolean>(store.queriesEnabled);
  return useQuery<BsConfig>(
    [QueryKeys.bishengConfig],
    () => dataService.getBishengConfig().then(data => {
      if (data.models) data.models = normalizeModelNames(data.models);
      // Ensure nested object fields have defaults to prevent runtime errors
      const defaultIcon = { image: '', enabled: false };
      if (!data.sidebarIcon) data.sidebarIcon = defaultIcon;
      if (!data.assistantIcon) data.assistantIcon = defaultIcon;
      if (!data.webSearch) data.webSearch = { enabled: false, tool: '', bingKey: '', bingUrl: '', prompt: '' };
      if (!data.voiceInput) data.voiceInput = { enabled: false, model: '' };
      if (!data.knowledgeBase) data.knowledgeBase = { enabled: false, prompt: '' };
      if (!data.fileUpload) data.fileUpload = { enabled: false, prompt: '' };
      if (!data.skillEntry) data.skillEntry = { enabled: false };
      if (!data.shougang) data.shougang = { enabled: false };

      const iconUrl = data.assistantIcon.image || window.BRAND_CONFIG?.assets?.favicon?.url;
      if (iconUrl) {
        const [existing, ...duplicates] = document.head.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]');
        duplicates.forEach((link) => link.remove());
        const favicon = existing ?? document.createElement('link');
        const href = withAppBaseUrl(iconUrl);
        if (favicon.getAttribute('href') !== href) favicon.href = href;
        if (!existing) {
          favicon.rel = 'icon';
          document.head.appendChild(favicon);
        }
      }
      return data;
    }),
    {
      ...modelConfigRefresh,
      // Share refreshes by query key while keeping consumer mounts inexpensive.
      refetchOnMount: false,
      ...config,
      enabled: (config?.enabled ?? true) === true && queriesEnabled,
    },
  );
};

export const useModelBuilding = () => {
  const [shouldPoll, setShouldPoll] = useState(true);

  const { data, refetch } = useQuery({
    queryKey: ['knowledgeStatus'],
    queryFn: async () => {
      const res = await getKnowledgeStatusApi();

      if (res.data?.status === 'success') {
        setShouldPoll(false);
        return false
      }
      return true
    },
    refetchOnWindowFocus: false,
    enabled: shouldPoll, // 由状态控制是否启用查询
    refetchInterval: shouldPoll ? 3000 : false, // 轮询间隔3秒，停止时设为false
  });

  return [data === undefined ? true : data, refetch] as const;
}
