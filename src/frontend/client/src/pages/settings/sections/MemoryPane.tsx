/**
 * Settings → Memory (F132, AC-68 / AC-88–90, AC-107).
 *
 * The "my memory" switch only decides whether chats read and write memory; the
 * list below and every action on it stay available while it is off (AC-90).
 * Every call acts on the signed-in user in the current tenant only.
 */
import {
  Badge, Button, cn, EmptyStateIllustration, SEARCH_RESULT_HIGHLIGHT_CLASS_NAME,
  SEARCH_RESULT_HIGHLIGHT_DURATION_MS, SEARCH_RESULT_HIGHLIGHT_STYLE, SearchInput, Select, StateView, Switch,
  SystemMaintenanceIllustration,
} from "@bisheng/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { useEffect, useRef, useState, type MouseEvent } from "react";
import {
  addMemoryItemApi,
  clearMemoryItemsApi,
  deleteMemoryItemApi,
  getMemorySettingApi,
  listMemoryItemsApi,
  memoryErrorMessage,
  updateMemorySettingApi,
  type MemoryItem,
  type MemoryItemInput,
  type MemorySetting,
} from "~/api/memory";
import { groupMemoryItems, MEMORY_ITEM_TYPES, memoryDate, memoryTypeLabel } from "~/components/Memory/memoryLabels";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "~/components/ui/Table";
import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { useLocalize } from "~/hooks";
import { useElementSize } from "~/hooks/useElementSize";
import { useConfirm } from "~/Providers/ConfirmContext";
import { MemoryDetailView } from "./MemoryDetailView";
import { MemoryItemEditor } from "./MemoryItemEditor";

export const MEMORY_ITEMS_QUERY_KEY = ["memory", "items"] as const;
const SETTING_QUERY_KEY = ["memory", "setting"] as const;
const ALL_CATEGORIES = 0;

function MemoryEmptyState({ title }: { title: string }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const { width, height } = useElementSize(containerRef);
  const size = width < 320 || height < 200 ? "inline" : height < 320 ? "panel" : "page";

  // Measure the available space independently of the state view's minimum height.
  return (
    <div ref={containerRef} className="flex min-h-12 flex-1 flex-col [container-type:size]">
      {size === "inline" ? (
        <StateView size="inline" className="flex-1" title={title} />
      ) : (
        <StateView size={size} className="h-auto flex-1" image={<EmptyStateIllustration />} title={title} />
      )}
    </div>
  );
}

interface MemoryPaneProps {
  highlightItemId?: string;
}

export function MemoryPane({ highlightItemId }: MemoryPaneProps) {
  const localize = useLocalize();
  const confirm = useConfirm();
  const queryClient = useQueryClient();
  const [editorOpen, setEditorOpen] = useState(false);
  const [actionError, setActionError] = useState("");
  const [selectedType, setSelectedType] = useState<string | null>(null);
  /** Filters rows by content as the user types; the full list is already loaded, so this stays client-side. */
  const [keyword, setKeyword] = useState("");
  const [highlightedItemId, setHighlightedItemId] = useState(highlightItemId);
  const highlightedRow = useRef<HTMLTableRowElement>(null);
  /** The memory shown in the detail dialog. */
  const [openedId, setOpenedId] = useState<string | null>(null);
  /** While an opened memory is being replaced by its new version, keep showing the old one. */
  const [replacing, setReplacing] = useState(false);
  const lastOpened = useRef<MemoryItem | null>(null);
  const detailTrigger = useRef<HTMLButtonElement | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);

  const itemsQuery = useQuery({ queryKey: MEMORY_ITEMS_QUERY_KEY, queryFn: listMemoryItemsApi });
  const settingQuery = useQuery({ queryKey: SETTING_QUERY_KEY, queryFn: getMemorySettingApi });
  const items = itemsQuery.data ?? [];
  const groups = groupMemoryItems(items);
  const query = keyword.trim().toLowerCase();
  const visibleItems = groups
    .filter(({ type }) => selectedType === null || type === selectedType)
    .flatMap((group) => group.items)
    .filter((item) => !query || item.content.toLowerCase().includes(query));
  const hasNoMatches = (selectedType !== null || query !== "") && visibleItems.length === 0;
  const itemsLoading = itemsQuery.isLoading || (itemsQuery.isError && itemsQuery.isFetching);
  // No setting row means on (AC-68 default); the switch shows that until loaded.
  const enabled = settingQuery.data?.enabled ?? true;
  const hasHighlightedItem = !itemsQuery.isError && visibleItems.some((item) => item.id === highlightedItemId);

  useEffect(() => {
    if (!hasHighlightedItem) return;
    let timer: number | undefined;
    const frame = window.requestAnimationFrame(() => {
      highlightedRow.current?.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
      timer = window.setTimeout(() => setHighlightedItemId(undefined), SEARCH_RESULT_HIGHLIGHT_DURATION_MS);
    });
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [hasHighlightedItem]);

  const refreshItems = () => queryClient.invalidateQueries({ queryKey: MEMORY_ITEMS_QUERY_KEY });

  const settingMutation = useMutation({
    mutationFn: updateMemorySettingApi,
    onSuccess: (setting: MemorySetting) => queryClient.setQueryData(SETTING_QUERY_KEY, setting),
    onError: (err) => setActionError(memoryErrorMessage(err, localize("memory.switch_failed"))),
  });

  const deleteMutation = useMutation({
    mutationFn: deleteMemoryItemApi,
    onSuccess: (_result, itemId) => {
      queryClient.setQueryData<MemoryItem[]>(
        MEMORY_ITEMS_QUERY_KEY,
        (current) => current?.filter((item) => item.id !== itemId),
      );
      setOpenedId((current) => (current === itemId ? null : current));
      void refreshItems();
    },
    onError: (err) => setActionError(memoryErrorMessage(err, localize("memory.delete_failed"))),
  });

  const clearMutation = useMutation({
    mutationFn: clearMemoryItemsApi,
    onSuccess: () => {
      queryClient.setQueryData<MemoryItem[]>(MEMORY_ITEMS_QUERY_KEY, []);
      void refreshItems();
    },
    onError: (err) => setActionError(memoryErrorMessage(err, localize("memory.clear_failed"))),
  });

  const handleClear = (event: MouseEvent<HTMLButtonElement>) => {
    const trigger = event.currentTarget;
    void confirm({
      variant: "destructive",
      title: localize("memory.clear_confirm_title"),
      description: localize("memory.clear_confirm_desc"),
      confirmText: localize("memory.clear_confirm_ok"),
      trigger,
      onConfirm: async () => {
        if (!trigger.isConnected) return;
        setActionError("");
        await clearMutation.mutateAsync();
      },
    });
  };

  const openEditor = () => {
    setActionError("");
    setEditorOpen(true);
  };

  // Only adding is by hand; an existing memory is changed by asking the AI in its details.
  const handleSubmit = async (input: MemoryItemInput) => {
    await addMemoryItemApi(input);
    await refreshItems();
  };

  const found = openedId ? items.find((item) => item.id === openedId) : undefined;
  if (found) lastOpened.current = found;
  // The new version only appears once the list reloads; until then the view stays mounted
  // on the old one, so its state (the "changed · undo" note) survives the switch.
  const opened = found ?? (openedId && replacing ? (lastOpened.current ?? undefined) : undefined);
  // Retain the last item while the dialog plays its closing animation.
  const detailItem = opened ?? lastOpened.current;

  const allCategoriesLabel = localize("memory.filter_all");
  const selectedTypeLabel = selectedType === null ? allCategoriesLabel : memoryTypeLabel(selectedType, localize);
  const categoryFilterLabel = `${localize("memory.filter_type")} · ${selectedTypeLabel}`;
  const categoryTypes = new Set([...MEMORY_ITEM_TYPES, ...groups.map(({ type }) => type)]);
  if (selectedType !== null) categoryTypes.add(selectedType);
  const categoryOptions = [
    { value: ALL_CATEGORIES, label: allCategoriesLabel },
    ...Array.from(categoryTypes).filter((type) => type.trim()).map((type) => ({
      value: type,
      label: memoryTypeLabel(type, localize),
    })),
  ];

  return (
    <div className="flex flex-1 flex-col gap-5">
      <section className="flex items-start justify-between gap-4 rounded-xl border border-border-base px-4 py-3">
        <div className="min-w-0">
          <div id="memory-switch-label" className="text-body font-medium text-text-1">
            {localize("memory.switch_label")}
          </div>
          <p className="mt-0.5 text-body-sm text-text-3">{localize("memory.switch_hint")}</p>
        </div>
        <Switch
          aria-labelledby="memory-switch-label"
          checked={enabled}
          loading={settingMutation.isLoading}
          onCheckedChange={(next) => {
            setActionError("");
            settingMutation.mutate(next);
          }}
        />
      </section>

      <section className="flex flex-1 flex-col gap-3" aria-busy={itemsLoading}>
        <div className="flex items-center justify-between gap-2">
          <h3 id="saved-memories-title" className="flex items-center gap-2 text-body font-medium text-text-1">
            {localize("memory.list_title")}
            <Badge count={items.length} className="bg-text-1/5 text-text-1" />
          </h3>
          <div className="flex items-center gap-2">
            {items.length > 0 && (
              <SearchInput
                size="small"
                className="w-48"
                value={keyword}
                onChange={(e) => {
                  setKeyword(e.target.value);
                  setHighlightedItemId(undefined);
                }}
                placeholder={localize("memory.search_placeholder")}
                aria-label={localize("memory.search_placeholder")}
                clearLabel={localize("com_ui_clear")}
              />
            )}
            <Button
              size="small"
              variant="outlined"
              color="danger"
              disabled={!items.length}
              onClick={handleClear}
            >
              {localize("memory.clear")}
            </Button>
            <Button ref={addButton} size="small" variant="outlined" onClick={openEditor}>
              {localize("memory.add")}
            </Button>
          </div>
        </div>

        {!opened && actionError && (
          <p role="alert" className="text-body-sm text-danger">
            {actionError}
          </p>
        )}

        {itemsLoading ? (
          <SkeletonGroup label={localize("com_list_loading")} local className="flex min-h-[320px] flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <Skeleton width="30%" height={14} />
              <Skeleton width={120} height={32} radius={6} />
            </div>
            {Array.from({ length: 5 }, (_, index) => (
              <div key={index} className="flex h-11 items-center gap-4 rounded-md bg-fill-1 px-4">
                <Skeleton width="62%" height={14} />
                <Skeleton width="18%" height={12} />
                <Skeleton width="14%" height={12} />
              </div>
            ))}
          </SkeletonGroup>
        ) : itemsQuery.isError ? (
          <StateView
            size="page"
            image={<SystemMaintenanceIllustration />}
            title={localize("memory.load_failed")}
            action={<Button onClick={() => void itemsQuery.refetch()}>{localize("memory.retry")}</Button>}
          />
        ) : items.length === 0 && selectedType === null ? (
          <MemoryEmptyState title={localize("memory.empty")} />
        ) : (
          <div className="flex flex-1 flex-col">
            <Table
              aria-labelledby="saved-memories-title"
              aria-describedby={hasNoMatches ? "filtered-memory-status" : undefined}
              className="min-w-[320px] table-fixed border-separate border-spacing-0 text-body text-text-1 [&_tr>:first-child]:rounded-l-md [&_tr>:last-child]:rounded-r-md"
              style={SEARCH_RESULT_HIGHLIGHT_STYLE}
              wrapperClassName="scrollbar-os shrink-0"
            >
              <TableHeader className="[&_th]:bg-fill-1 [&_tr]:border-0">
                <TableRow className="border-0 hover:bg-transparent">
                  <TableHead scope="col" className="h-11 px-2 text-text-2/85 md:px-4">
                    {localize("memory.field.content")}
                  </TableHead>
                  <TableHead scope="col" className="h-11 w-28 px-2 text-text-2/85 md:px-4">
                    <span className="inline-flex items-center gap-1 whitespace-nowrap">
                      {localize("memory.field.type")}
                      <Select
                        aria-label={categoryFilterLabel}
                        size="small"
                        variant="icon"
                        options={categoryOptions}
                        value={selectedType ?? ALL_CATEGORIES}
                        onChange={(value) => {
                          setSelectedType(typeof value === "string" ? value : null);
                          setHighlightedItemId(undefined);
                        }}
                        trigger={
                          <Button
                            type="button"
                            size="small"
                            variant="text"
                            color={selectedType === null ? "default" : "primary"}
                            iconOnly
                            aria-label={categoryFilterLabel}
                          >
                            <Outlined.Filter aria-hidden className={selectedType === null ? "text-text-3" : undefined} />
                          </Button>
                        }
                      />
                    </span>
                  </TableHead>
                  <TableHead scope="col" className="h-11 w-32 whitespace-nowrap px-2 text-text-2/85 md:px-4">
                    {localize("memory.updated_at")}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {visibleItems.map((item) => (
                  <TableRow
                    key={item.id}
                    ref={item.id === highlightedItemId ? highlightedRow : undefined}
                    className={cn(
                      "border-0 hover:bg-transparent [&>td]:transition-colors [&>td]:even:bg-fill-1/60 [&>td]:hover:bg-fill-2",
                      item.id === highlightedItemId && SEARCH_RESULT_HIGHLIGHT_CLASS_NAME,
                    )}
                  >
                    <TableCell className="px-2 py-0 md:px-4">
                      <button
                        type="button"
                        className="block min-h-11 w-full cursor-pointer truncate rounded-sm text-left hover:text-blue-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500"
                        onClick={(event) => {
                          setActionError("");
                          detailTrigger.current = event.currentTarget;
                          setOpenedId(item.id);
                        }}
                      >
                        {item.content}
                      </button>
                    </TableCell>
                    <TableCell className="truncate px-2 py-0 md:px-4">
                      {memoryTypeLabel(item.type, localize)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap px-2 py-0 tabular-nums md:px-4">
                      {memoryDate(item.recorded_at) || "—"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <div
              id="filtered-memory-status"
              role="status"
              className={hasNoMatches ? "flex flex-1 flex-col" : undefined}
            >
              {hasNoMatches && <MemoryEmptyState title={localize("memory.filter_empty")} />}
            </div>
          </div>
        )}
      </section>

      {detailItem && (
        <MemoryDetailView
          open={Boolean(opened)}
          item={detailItem}
          onClose={() => setOpenedId(null)}
          onRestoreFocus={() => {
            const trigger = detailTrigger.current;
            (trigger?.isConnected ? trigger : addButton.current)?.focus({ preventScroll: true });
          }}
          deleting={deleteMutation.isLoading}
          deleteError={actionError}
          onDelete={(item) => {
            setActionError("");
            deleteMutation.mutate(item.id);
          }}
          onReplaced={async (newItemId) => {
            setReplacing(true);
            setOpenedId(newItemId);
            try {
              await refreshItems();
            } finally {
              setReplacing(false);
            }
          }}
        />
      )}

      <MemoryItemEditor open={editorOpen} onOpenChange={setEditorOpen} onSubmit={handleSubmit} />
    </div>
  );
}
