import {
  listNavigationSpaces, NAVIGATION_PAGE_SIZE, type SpaceSection, type SpaceSort,
} from "@/controllers/API/knowledgeSpaceNavigation";
import { useInfiniteQuery } from "@tanstack/react-query";
import {
  knowledgeSpaceApi,
  type KnowledgeSpaceInfo,
  type KnowledgeAdminQuery,
} from "@/controllers/API/knowledgeSpace";
import {
  knowledgeQueryKeys,
  type KnowledgeQueryScope,
} from "@/controllers/hooks/knowledge";

type LegacyPage = { rows: KnowledgeSpaceInfo[]; offset: number };

export function useNavigationPages(
  scope: KnowledgeQueryScope, section: SpaceSection, enabled: boolean, sort: SpaceSort = "update_time",
) {
  return useInfiniteQuery({
    queryKey: [...knowledgeQueryKeys.scope(scope), "navigation-sections", section, sort],
    queryFn: async ({ pageParam = 1 }: { pageParam?: number | LegacyPage }) => {
      const page = typeof pageParam === "number" ? pageParam : 1;
      const result = typeof pageParam === "number"
        ? await listNavigationSpaces(section, sort, page)
        : pageParam.rows;
      // Older servers ignore page parameters. Reuse the array instead of downloading it again.
      if (Array.isArray(result)) {
        const offset = typeof pageParam === "number" ? 0 : pageParam.offset;
        const end = offset + NAVIGATION_PAGE_SIZE;
        return {
          data: result.slice(offset, end),
          next: end < result.length ? { rows: result, offset: end } : undefined,
          legacy: result,
        };
      }
      if (!result.data.length && result.total > page * NAVIGATION_PAGE_SIZE)
        throw new Error("Invalid navigation page");
      return { data: result.data, next: page * NAVIGATION_PAGE_SIZE < result.total ? page + 1 : undefined, legacy: undefined };
    },
    getNextPageParam: (last) => last.next,
    enabled: enabled && scope.view === "ordinary",
    staleTime: 30_000,
    cacheTime: 0,
    retry: false,
  });
}

/** Search ordinary visibility or page the trusted management catalog, never mix them. */
export function useSpaceCatalog(
  scope: KnowledgeQueryScope,
  keyword: string,
  enabled: boolean,
  hasAbnormal = false,
  spaceKind?: KnowledgeAdminQuery["space_kind"],
  orderBy: KnowledgeAdminQuery["order_by"] = "update_time",
) {
  return useInfiniteQuery({
    queryKey: [
      ...knowledgeQueryKeys.scope(scope),
      "navigation-catalog",
      keyword,
      hasAbnormal,
      spaceKind,
      orderBy,
    ],
    queryFn: async ({
      pageParam,
      signal,
    }): Promise<{ data: KnowledgeSpaceInfo[]; next?: number | string }> => {
      if (signal?.aborted)
        throw new DOMException("Retired navigation read", "AbortError");
      if (scope.view === "admin") {
        const page = typeof pageParam === "number" ? pageParam : 1;
        const result = await knowledgeSpaceApi.listAdminSpaces({
          page,
          ...(spaceKind ? { space_kind: spaceKind } : {}),
          ...(orderBy !== "update_time" ? { order_by: orderBy } : {}),
          page_size: NAVIGATION_PAGE_SIZE,
          ...(keyword ? { keyword } : {}),
          ...(hasAbnormal ? { has_abnormal: true } : {}),
        });
        if (result.total > page * NAVIGATION_PAGE_SIZE && !result.data.length)
          throw new Error("Invalid management space page");
        return {
          data: result.data,
          next: page * NAVIGATION_PAGE_SIZE < result.total ? page + 1 : undefined,
        };
      }
      const result = await knowledgeSpaceApi.listVisibleSpaces({
        navigation: true,
        page_size: NAVIGATION_PAGE_SIZE,
        ...(keyword ? { keyword } : {}),
        ...(typeof pageParam === "string" ? { cursor: pageParam } : {}),
      });
      if (
        result.has_more &&
        (!result.next_cursor || result.next_cursor === pageParam)
      )
        throw new Error("Invalid visible space cursor");
      return {
        data: result.data,
        next: result.has_more ? (result.next_cursor ?? undefined) : undefined,
      };
    },
    getNextPageParam: (page) => page.next,
    enabled,
    staleTime: 30_000,
    cacheTime: 0,
    retry: false,
  });
}
