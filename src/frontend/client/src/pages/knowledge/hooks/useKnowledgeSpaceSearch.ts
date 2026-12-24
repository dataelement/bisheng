import { useInfiniteQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { searchKnowledgeSpaces } from '~/api/knowledge';
import { useAuthContext } from '~/hooks';
import type { HomeCategory, HomeSort, HomeSpace } from '../home/vnext/homeSpaces';

export function useKnowledgeSpaceSearch(keyword: string, category: HomeCategory, sort: HomeSort, enabled: boolean) {
  const { user } = useAuthContext();
  const [composing, setComposing] = useState(false);
  const [submitted, setSubmitted] = useState('');
  useEffect(() => {
    if (composing || !keyword) {
      setSubmitted('');
      return;
    }
    const timer = window.setTimeout(() => setSubmitted(keyword), 100);
    return () => window.clearTimeout(timer);
  }, [keyword, composing]);

  const ready = enabled && !!keyword && !composing && submitted === keyword;
  const query = useInfiniteQuery({
    queryKey: ['knowledgeSpaces', 'search', user?.tenant_id, user?.id, ready ? keyword : '', category, sort],
    enabled: ready,
    cacheTime: 0,
    retry: false,
    queryFn: ({ pageParam, signal }) => searchKnowledgeSpaces(keyword, category, sort, pageParam, signal),
    getNextPageParam: (page) => page.next ?? undefined,
  });
  const groups = useMemo(() => {
    // The server resolves the source before pagination. Preserve its cross-group cursor order.
    const result: Record<HomeCategory, HomeSpace[]> = { all: [], department: [], created: [], joined: [] };
    const seen = new Set<string>();
    for (const page of query.data?.pages ?? []) {
      for (const space of page.rows) {
        if (seen.has(space.id)) continue;
        seen.add(space.id);
        const item = { space, source: space.source };
        result.all.push(item);
        result[item.source].push(item);
      }
    }
    return result;
  }, [query.data]);
  return {
    groups, error: query.error, retry: () => { void query.refetch(); },
    loading: !ready || query.isLoading || (!groups.all.length && !!query.hasNextPage),
    refreshing: query.isFetching,
    hasMore: !!query.hasNextPage,
    loadMore: ready && query.hasNextPage && !query.isFetching && !query.error
      ? () => { void query.fetchNextPage({ cancelRefetch: false }); } : undefined,
    inputProps: {
      onCompositionStart: () => setComposing(true),
      onCompositionEnd: () => setComposing(false),
      onKeyDown: (event: React.KeyboardEvent<HTMLInputElement>) => {
        if (event.key === 'Enter' && !event.nativeEvent.isComposing && !composing) setSubmitted(keyword);
      },
    },
  };
}
