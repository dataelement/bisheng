import { useQuery, useQueryClient, useQueries, type QueryClient } from "@tanstack/react-query";
import {
  knowledgeSpaceApi,
  type KnowledgeSpaceInfo,
} from "@/controllers/API/knowledgeSpace";
import {
  listNavigationSpaces,
  type SpaceSection,
} from "@/controllers/API/knowledgeSpaceNavigation";
import {
  knowledgeQueryKeys,
  type KnowledgeQueryScope,
} from "@/controllers/hooks/knowledge";

import { useSpaceCatalog } from "./useSpaceCatalog";

const sections: SpaceSection[] = ["department", "created", "joined"];
const noExclusions: ReadonlySet<number> = new Set();

export function retiredKnowledgeSpacesKey(scope: KnowledgeQueryScope) {
  return [
    "retired-knowledge-spaces",
    scope.identityKey,
    scope.tenantId,
    scope.managementTenantId,
    scope.view,
  ] as const;
}

/** Survives the filelib route remount that drops component state after deletion. */
export function rememberRetiredKnowledgeSpace(
  client: QueryClient,
  scope: KnowledgeQueryScope,
  id: number,
) {
  const key = retiredKnowledgeSpacesKey(scope);
  client.setQueryData<readonly number[]>(key, (current) =>
    current?.includes(id) ? current : [...(current ?? []), id],
  );
}

function useRetiredSpaces(scope: KnowledgeQueryScope) {
  const client = useQueryClient();
  const key = retiredKnowledgeSpacesKey(scope);
  const retired = useQuery({
    queryKey: key,
    queryFn: () => client.getQueryData<readonly number[]>(key) ?? [],
    initialData: [] as readonly number[],
    staleTime: Infinity,
    cacheTime: Infinity,
  });
  return retired.data ?? [];
}
function available(
  rows: KnowledgeSpaceInfo[],
  scope: KnowledgeQueryScope,
  excluded: ReadonlySet<number>,
) {
  return rows.find(
    (row) =>
      Number.isSafeInteger(row.id) &&
      row.id > 0 &&
      !excluded.has(row.id) &&
      (row.tenant_id == null || row.tenant_id === scope.tenantId),
  );
}
export function useInitialSpace(
  scope: KnowledgeQueryScope,
  enabled: boolean,
  excluded: ReadonlySet<number> = noExclusions,
) {
  const retired = useRetiredSpaces(scope);
  const blocked = new Set<number>([...excluded, ...retired]);
  const managed = enabled && scope.view === "admin";
  const department = useSpaceCatalog(scope, "", managed, false, "department");
  const firstDepartment = available(department.data?.pages[0]?.data ?? [], scope, blocked);
  const personal = useSpaceCatalog(
    scope, "", managed && department.isSuccess && !firstDepartment, false, "normal",
  );
  const groups = useQueries({
    queries: sections.map((section) => ({
      queryKey: [
        ...knowledgeQueryKeys.scope(scope),
        "navigation-sections",
        section,
        "update_time",
      ],
      queryFn: () => listNavigationSpaces(section, "update_time"),
      enabled: enabled && scope.view === "ordinary",
      retry: false,
      cacheTime: 0,
    })),
  });
  const ready = groups.every((query) => query.isSuccess);
  const first = ready
    ? groups.map((query) => available(query.data ?? [], scope, blocked)).find(Boolean)
    : undefined;
  // Child-only grants may be absent from the personal navigation groups.
  const fallback = useQuery({
    queryKey: [
      ...knowledgeQueryKeys.scope(scope),
      "initial-visible-space",
      [...blocked].sort((left, right) => left - right),
    ],
    queryFn: async ({ signal }) => {
      let cursor: string | undefined;
      const seen = new Set<string>();
      while (!signal?.aborted) {
        const page = await knowledgeSpaceApi.listVisibleSpaces({
          page_size: 1,
          ...(cursor ? { cursor } : {}),
        });
        const row = available(page.data, scope, blocked);
        if (row || !page.has_more) return row ?? null;
        if (!page.next_cursor || seen.has(page.next_cursor))
          throw new Error("Invalid visible-space cursor");
        cursor = page.next_cursor;
        seen.add(cursor);
      }
      throw new DOMException("Retired initial space read", "AbortError");
    },
    enabled: enabled && scope.view === "ordinary" && ready && !first,
    retry: false,
    cacheTime: 0,
  });
  if (scope.view === "admin") {
    const admin = department.isSuccess && !firstDepartment ? personal : department;
    return {
      space: firstDepartment ?? available(personal.data?.pages[0]?.data ?? [], scope, blocked),
      loading: enabled && admin.isInitialLoading,
      error: admin.isError,
      retry: () => admin.refetch(),
    };
  }
  return {
    space: first ?? (ready ? (fallback.data ?? undefined) : undefined),
    loading:
      enabled &&
      ((!ready && !groups.some((query) => query.isError)) ||
        (ready && !first && fallback.isInitialLoading)),
    error:
      groups.some((query) => query.isError) ||
      (ready && !first && fallback.isError),
    retry: () =>
      Promise.all([
        ...groups
          .filter((query) => query.isError)
          .map((query) => query.refetch()),
        ...(fallback.isError ? [fallback.refetch()] : []),
      ]),
  };
}
