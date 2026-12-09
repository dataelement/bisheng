import { useQuery } from '@tanstack/react-query';
import { checkResourceAction } from '~/api/permission';
import type { SelectedOrgKb } from '~/store/modeltype';
import { useAuthContext } from './AuthContext';
import useLocalize from './useLocalize';
import { getVisibleKnowledgeAccess, updateVisibleKnowledgeAccess, VISIBLE_KNOWLEDGE_ACCESS_STALE_TIME } from './visibleKnowledgeAccess';

/** Persisted intent needs a check; a fresh server-filtered list already establishes access. */
export function useKnowledgeSpaceAccess<T extends SelectedOrgKb>(selection: T[], scope: string, enabled = true) {
  const { user, token } = useAuthContext();
  const localize = useLocalize();
  const spaces = selection.filter((item) => item.type === 'space');
  const ids = [...new Set(spaces.map((item) => item.id))].sort();
  const listedAccess = spaces.map((item) => getVisibleKnowledgeAccess(item, user, token));
  const listedAt = listedAccess.map((access) => access?.updatedAt ?? 0);
  const freshList = listedAt.length > 0 && listedAt.every(Boolean);
  const active = enabled && ids.length > 0;
  const query = useQuery({
    queryKey: ['chatKnowledgeAccess', user?.id, scope, ids, listedAt],
    queryFn: async ({ signal }) => Object.fromEntries(await Promise.all(ids.map(async (id) => {
      const result = await checkResourceAction({
        resource_type: 'knowledge_space', resource_id: id, action: 'visible',
      }, { signal });
      if (typeof result?.allowed !== 'boolean') throw new Error('Invalid space permission result');
      spaces.filter((item) => item.id === id).forEach((item) => updateVisibleKnowledgeAccess(item, result.allowed));
      return [id, result.allowed] as const;
    }))),
    initialData: freshList ? Object.fromEntries(spaces.map((item, index) => [item.id, listedAccess[index]?.allowed])) : undefined,
    initialDataUpdatedAt: freshList ? Math.min(...listedAt) : undefined,
    enabled: active && user?.id != null,
    staleTime: freshList ? VISIBLE_KNOWLEDGE_ACCESS_STALE_TIME : 0,
    cacheTime: 0,
    retry: false,
    refetchOnMount: true,
    refetchOnWindowFocus: 'always',
    refetchOnReconnect: 'always',
  });
  const unavailable = active
    ? selection.filter((item) => item.type === 'space' && query.data?.[item.id] === false) : [];
  const available = unavailable.length
    ? selection.filter((item) => item.type !== 'space' || query.data?.[item.id] !== false) : selection;
  const checking = active && (query.isFetching || query.status === 'loading');
  const failed = active && query.isError;
  const message = unavailable.length
    ? localize('knowledgeAccess.revoked', { names: unavailable.map((item) => item.name).join(', ') })
    : failed ? localize('knowledgeAccess.failed') : '';
  return { available, message, blocked: active && (checking || failed || unavailable.length > 0),
    checking, verifying: active && query.isFetching, failed, retry: query.refetch };
}
