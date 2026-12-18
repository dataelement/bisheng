import { useQuery } from '@tanstack/react-query';
import { checkResourceAction } from '~/api/permission';
import type { SelectedOrgKb } from '~/store/modeltype';
import { useAuthContext } from './AuthContext';
import { RESTORED_KNOWLEDGE, type ConversationKnowledge } from './useConversationKnowledge';
import useLocalize from './useLocalize';

export function useKnowledgeSpaceAccess(
  selection: ConversationKnowledge[],
  restored: SelectedOrgKb[],
  scope: string,
  enabled = true,
) {
  const { user } = useAuthContext();
  const localize = useLocalize();
  const ids = new Set(restored.filter((item) => item.type === 'space').map((item) => item.id));
  const active = enabled && user?.id != null && ids.size > 0;
  const query = useQuery({
    queryKey: ['chatKnowledgeAccess', user?.id, scope, [...ids].sort()],
    queryFn: async ({ signal }) => Object.fromEntries(await Promise.all([...ids].map(async (id) => {
      const result = await checkResourceAction({
        resource_type: 'knowledge_space', resource_id: id, action: 'visible',
      }, { signal });
      if (typeof result?.allowed !== 'boolean') throw new Error('Invalid space permission result');
      return [id, result.allowed] as const;
    }))),
    enabled: active,
    staleTime: Infinity,
    cacheTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  // A new choice from the server-filtered picker can supersede a restored item with the same ID.
  const remaining = active
    ? selection.filter((item) => item.type === 'space' && ids.has(item.id) && item[RESTORED_KNOWLEDGE])
    : [];
  const unavailable = remaining.filter((item) => query.data?.[item.id] === false);
  const available = unavailable.length ? selection.filter((item) => !unavailable.includes(item)) : selection;
  const checking = remaining.length > 0 && query.isLoading;
  const failed = remaining.length > 0 && query.isError;
  const message = unavailable.length
    ? localize('knowledgeAccess.revoked', { names: unavailable.map((item) => item.name).join(', ') })
    : failed ? localize('knowledgeAccess.failed') : '';
  return { available, message, blocked: checking || failed || unavailable.length > 0 };
}
