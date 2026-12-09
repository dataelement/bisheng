/**
 * The memories one search step returned, listed where the step is (F132, AC-87).
 *
 * A step event carries item ids only. The text comes from the owner's own item
 * list, so a viewer who is not the owner — or an item deleted since — finds no
 * match, and the list says the items are gone instead of showing anyone else's
 * memory. Each result links to memory settings.
 */
import { Button } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { Link, useLocation } from "react-router-dom";
import { listMemoryItemsApi, type MemoryItem } from "~/api/memory";
import { useLocalize } from "~/hooks";
import { createSettingsRouteState } from "~/pages/settings/settingsHistory";

/** Same key as the settings page, so a delete in either place updates both. */
const MEMORY_ITEMS_KEY = ["memory", "items"] as const;

export interface MemorySearchHitsProps {
  itemIds: string[];
}

export function MemorySearchHits({ itemIds }: MemorySearchHitsProps) {
  const localize = useLocalize();
  const location = useLocation();
  const { data, isError, refetch } = useQuery({
    queryKey: MEMORY_ITEMS_KEY,
    queryFn: listMemoryItemsApi,
    staleTime: 30_000,
  });
  if (isError) {
    return (
      <div className="flex items-center gap-2 text-xs leading-5 text-text-3">
        {localize("memory.load_failed")}
        <Button size="small" variant="text" color="default" onClick={() => void refetch()}>
          {localize("memory.retry")}
        </Button>
      </div>
    );
  }
  if (!data) return <p className="text-xs leading-5 text-text-3">{localize("memory.loading")}</p>;

  const byId = new Map(data.map((item) => [item.id, item]));
  const hits = itemIds.map((id) => byId.get(id)).filter((item): item is MemoryItem => !!item);
  if (!hits.length) return <p className="text-xs leading-5 text-text-3">{localize("memory.step.hits_gone")}</p>;

  const settingsState = createSettingsRouteState(location, window.history.state?.idx);
  return (
    <ul className="flex flex-col gap-1.5" data-slot="memory-search-hits">
      {hits.map((item) => (
        <li key={item.id}>
          <Link
            to="/settings/memory"
            state={{ ...settingsState, memoryItemId: item.id }}
            className="group/memory-hit inline-block max-w-full whitespace-pre-wrap break-words rounded-sm text-caption text-text-2 hover:text-blue-500 focus-visible:text-blue-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500 coarse-pointer:min-w-11 coarse-pointer:py-3"
          >
            {item.content}
            <Outlined.ArrowRightUp
              aria-hidden="true"
              className="ml-1 inline-block size-3.5 align-text-bottom opacity-0 group-hover/memory-hit:opacity-100 group-focus-visible/memory-hit:opacity-100 coarse-pointer:opacity-100"
            />
          </Link>
        </li>
      ))}
    </ul>
  );
}
