import type { InfiniteData, QueryClient } from "@tanstack/react-query";
import type { KnowledgeSpaceInfo } from "@/controllers/API/knowledgeSpace";
import type { SpaceSection } from "@/controllers/API/knowledgeSpaceNavigation";
import { knowledgeQueryKeys, type KnowledgeQueryScope } from "@/controllers/hooks/knowledge";

type Page = { data: KnowledgeSpaceInfo[]; legacy?: KnowledgeSpaceInfo[] };

export async function refreshNavigation(
  client: QueryClient,
  scope: KnowledgeQueryScope,
  spaceId: number,
  change: { pin: SpaceSection } | { root: boolean },
) {
  const prefix = knowledgeQueryKeys.scope(scope);
  const contains = (page: Page) => (page.legacy ?? page.data).some((row) => row.id === spaceId);
  const queries = client.getQueryCache().findAll({
    queryKey: prefix,
    predicate: ({ queryKey }) => ["navigation-sections", "navigation-catalog"].includes(String(queryKey[prefix.length])),
  });
  const matches = queries.filter(({ state }) => (state.data as InfiniteData<Page> | undefined)?.pages.some(contains));
  const hasGroup = matches.some(({ queryKey }) => scope.view === "admin" || queryKey[prefix.length] === "navigation-sections");
  await Promise.all(queries.map((query) => {
    const { queryKey } = query;
    const group = queryKey[prefix.length] === "navigation-sections";
    const sort = queryKey.at(-1);
    if ("pin" in change) {
      // A pin from search can move a previously unloaded row onto page one.
      if (group ? queryKey[prefix.length + 1] !== change.pin : !matches.includes(query)) return;
    } else {
      // Folder writes bump update_time. A deep link may target an unloaded page.
      const search = !group && scope.view === "ordinary" && !!queryKey[prefix.length + 1];
      if (!matches.includes(query) && hasGroup && !search && query.state.data) return;
      const filtered = !group && !!queryKey[prefix.length + 2];
      if (sort !== "update_time" && !filtered) {
        if (!change.root) return;
        return client.invalidateQueries({ queryKey, exact: true, refetchPage: contains });
      }
    }
    return client.invalidateQueries({ queryKey, exact: true });
  }));
}
