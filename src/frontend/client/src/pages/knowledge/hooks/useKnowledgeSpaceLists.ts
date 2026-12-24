import { useMemo } from 'react';
import { useInfiniteQuery, type InfiniteData } from '@tanstack/react-query';
import { getKnowledgeSpacePage, type SpaceListOrder, type SpacePage, type SpaceSection } from '~/api/knowledge';

interface SpaceListOptions {
  enabled?: boolean;
  mineOrder?: SpaceListOrder;
  joinedOrder?: SpaceListOrder;
  departmentOrder?: SpaceListOrder;
}

export type SpaceListCache = InfiniteData<SpacePage>;

function useSpaceList(section: SpaceSection, order: SpaceListOrder, enabled: boolean) {
  const query = useInfiniteQuery({
    queryKey: ['knowledgeSpaces', section, order],
    queryFn: ({ pageParam = 1 }) => getKnowledgeSpacePage(section, order, pageParam),
    getNextPageParam: (page) => page.next,
    enabled,
  });
  const data = useMemo(() => {
    if (!query.data) return undefined;
    const rows = query.data.pages.flatMap((page) => page.rows);
    return [...new Map(rows.map((row) => [row.id, row])).values()];
  }, [query.data]);
  const { data: result, error, isLoading, isFetching, isFetched, hasNextPage, fetchNextPage, refetch } = query;
  return useMemo(() => {
    const pages = result?.pages;
    const total = pages?.[pages.length - 1]?.total;
    return {
      data, isLoading, isFetching, isFetched, hasNextPage, total,
      error,
      loadMore: enabled && hasNextPage && !isFetching && !error
        ? () => fetchNextPage({ cancelRefetch: false }) : undefined,
      retry: () => refetch(),
    };
  }, [data, result, error, isLoading, isFetching, isFetched, hasNextPage, enabled, fetchNextPage, refetch]);
}

export function useKnowledgeSpaceLists({
  enabled = true, mineOrder = 'update_time', joinedOrder = 'update_time', departmentOrder = 'update_time',
}: SpaceListOptions = {}) {
  const mine = useSpaceList('mine', mineOrder, enabled);
  const joined = useSpaceList('joined', joinedOrder, enabled);
  const department = useSpaceList('department', departmentOrder, enabled);
  return {
    mine, joined, department,
    error: mine.error ?? joined.error ?? department.error,
    retry: () => { void Promise.allSettled([mine, joined, department].filter((list) => list.error).map((list) => list.retry())); },
  };
}
