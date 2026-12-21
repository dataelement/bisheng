import { useQuery } from '@tanstack/react-query';
import { useCallback, useId } from 'react';
import type { AppItem } from '~/@types/app';
import { checkResourceAction, type ResourceType } from '~/api/permission';
import { HOSTED_APP_FLOW_TYPE } from '../appTypes';
import { hasAppShareEntry } from '../appUtils';

type AppPermissionResourceType = Extract<ResourceType, 'workflow' | 'assistant' | 'app'>;

const SHARE_PERMISSION_STALE_TIME_MS = 5 * 60 * 1000;

export function getAppPermissionResourceType(flowType: number): AppPermissionResourceType | null {
  if (flowType === 10) return 'workflow';
  if (flowType === 5) return 'assistant';
  if (flowType === HOSTED_APP_FLOW_TYPE) return 'app';
  return null;
}

/** Resolve an app's share action only after its card becomes interactive. */
export function useLazyAppSharePermission(
  app: Pick<AppItem, 'id' | 'flow_type' | 'can_share' | 'app_state' | 'slug'>,
  canHover = true,
  listSeq?: number,
) {
  const resourceType = getAppPermissionResourceType(app.flow_type);
  const hosted = resourceType === 'app';
  const hasEntry = hasAppShareEntry(app);
  // A newly loaded hosted card must not inherit even an in-flight check from the old list.
  const cardId = useId();
  const key = ['app-share-permission', resourceType, String(app.id)];
  const { data, isFetching, isStale, isSuccess, refetch } = useQuery({
    queryKey: hosted ? [...key, cardId, listSeq] : key,
    queryFn: async () => {
      if (!resourceType) return false;
      const payload = { resource_type: resourceType, resource_id: String(app.id), action: 'share' };
      const result = hosted
        ? await checkResourceAction(payload, { showError: false })
        : await checkResourceAction(payload);
      return result.allowed === true;
    },
    enabled: false,
    initialData: hosted ? undefined : app.can_share,
    cacheTime: hosted ? 0 : undefined,
    staleTime: SHARE_PERMISSION_STALE_TIME_MS,
    retry: false,
  });

  const fresh = !isStale && (!hosted || isSuccess);
  const ensureSharePermission = useCallback(async () => {
    if (!canHover || !hasEntry || app.can_share !== undefined || !resourceType || isFetching) return;
    if (data !== undefined && fresh) return;
    await refetch();
  }, [app.can_share, canHover, data, fresh, hasEntry, isFetching, refetch, resourceType]);

  const allowed = data === true && (!hosted || (canHover && fresh && !isFetching));
  return {
    canShare: hasEntry && (app.can_share === undefined ? allowed : app.can_share === true),
    ensureSharePermission,
  };
}
