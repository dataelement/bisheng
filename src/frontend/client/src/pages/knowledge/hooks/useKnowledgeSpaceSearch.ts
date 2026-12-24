import { useInfiniteQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { searchKnowledgeSpaces } from '~/api/knowledge';
import { useAuthContext } from '~/hooks';
import { groupHomeSpaces, type HomeCategory, type HomeSort } from '../home/vnext/homeSpaces';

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
    const rows = query.data?.pages.flatMap((page) => page.rows) ?? [];
    return groupHomeSpaces(
      rows.filter((row) => row.source === 'created'),
      rows.filter((row) => row.source === 'joined'),
      rows.filter((row) => row.source === 'department'),
    );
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
