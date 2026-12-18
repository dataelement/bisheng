import { useEffect, useState } from 'react';
import { getFrequently } from '~/api/apps';
import { useAppRuntimeEnabled } from '~/hooks/useAppRuntimeEnabled';
import { type AppTypeFilter, appTypeFilters, flowTypeForFilter } from '../appTypes';

export type AppTypeCounts = Partial<Record<AppTypeFilter, number>>;

type UsedAppsResponse = { data?: { list?: unknown[]; total?: number } };

/**
 * How many apps sit behind each kind tab, the way the knowledge-space home tabs
 * report their list lengths. The app centre pages on the server, so the numbers
 * cannot be counted from the loaded cards: each kind's `total` comes from one
 * one-row request to the same recently-used endpoint the list itself uses.
 *
 * Counts are decoration — a failed request just leaves the tab row as it was.
 */
export function useAppTypeCounts(): AppTypeCounts {
  const runtimeEnabled = useAppRuntimeEnabled();
  const [counts, setCounts] = useState<AppTypeCounts>({});

  useEffect(() => {
    let cancelled = false;
    Promise.all(
      appTypeFilters(runtimeEnabled).map(async (filter) => {
        const res = await getFrequently(1, 1, flowTypeForFilter(filter));
        const total = Number((res as UsedAppsResponse)?.data?.total ?? NaN);
        return [filter, Number.isFinite(total) ? total : 0] as const;
      }),
    )
      .then((pairs) => {
        if (!cancelled) setCounts(Object.fromEntries(pairs));
      })
      .catch(() => {
        // Leave the badges off; the tabs stay usable without them.
      });
    return () => {
      cancelled = true;
    };
  }, [runtimeEnabled]);

  return counts;
}