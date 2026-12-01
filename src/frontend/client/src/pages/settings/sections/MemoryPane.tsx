/**
 * Settings → Memory (F132, AC-68 / AC-88–90, AC-107).
 *
 * The "my memory" switch only decides whether chats read and write memory; the
 * list below and every action on it stay available while it is off (AC-90).
 * Every call acts on the signed-in user in the current tenant only.
 */
import {
  Button, cn, EmptyStateIllustration, Modal, SEARCH_RESULT_HIGHLIGHT_CLASS_NAME,
  SEARCH_RESULT_HIGHLIGHT_DURATION_MS, SEARCH_RESULT_HIGHLIGHT_STYLE, StateView, Switch,
} from "@bisheng/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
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
import { groupMemoryItems, memoryDate, memoryTypeLabel } from "~/components/Memory/memoryLabels";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "~/components/ui/Table";
import { useLocalize } from "~/hooks";
import { useElementSize } from "~/hooks/useElementSize";
import { MemoryDetailView } from "./MemoryDetailView";
import { MemoryItemEditor } from "./MemoryItemEditor";

export const MEMORY_ITEMS_QUERY_KEY = ["memory", "items"] as const;
const SETTING_QUERY_KEY = ["memory", "setting"] as const;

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
  const queryClient = useQueryClient();
  const [editorOpen, setEditorOpen] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [actionError, setActionError] = useState("");
  const [highlightedItemId, setHighlightedItemId] = useState(highlightItemId);
  const highlightedRow = useRef<HTMLTableRowElement>(null);
  /** The memory opened in its own view; null shows the list. */
  const [openedId, setOpenedId] = useState<string | null>(null);
  /** While an opened memory is being replaced by its new version, keep showing the old one. */
  const [replacing, setReplacing] = useState(false);
  const lastOpened = useRef<MemoryItem | null>(null);

  const itemsQuery = useQuery({ queryKey: MEMORY_ITEMS_QUERY_KEY, queryFn: listMemoryItemsApi });
  const settingQuery = useQuery({ queryKey: SETTING_QUERY_KEY, queryFn: getMemorySettingApi });
  const items = itemsQuery.data ?? [];
  // No setting row means on (AC-68 default); the switch shows that until loaded.
  const enabled = settingQuery.data?.enabled ?? true;
  const hasHighlightedItem = !itemsQuery.isError && items.some((item) => item.id === highlightedItemId);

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
      setOpenedId((current) => (current === itemId ? null : current));
      return refreshItems();
    },
    onError: (err) => setActionError(memoryErrorMessage(err, localize("memory.delete_failed"))),
  });

  const clearMutation = useMutation({
    mutationFn: clearMemoryItemsApi,
    onSuccess: () => {
      setConfirmClear(false);
      return refreshItems();
    },
    onError: (err) => {
      setConfirmClear(false);
      setActionError(memoryErrorMessage(err, localize("memory.clear_failed")));
    },
  });

  const openEditor = () => {
    setActionError("");
    setEditorOpen(true);
  };

  // Only adding is by hand; an existing memory is changed by asking the AI on its own view.
  const handleSubmit = async (input: MemoryItemInput) => {
    await addMemoryItemApi(input);
    await refreshItems();
  };

  const found = openedId ? items.find((item) => item.id === openedId) : undefined;
  if (found) lastOpened.current = found;
  // The new version only appears once the list reloads; until then the view stays mounted
  // on the old one, so its state (the "changed · undo" note) survives the switch.
  const opened = found ?? (openedId && replacing ? (lastOpened.current ?? undefined) : undefined);
  const dialogs = (
    <MemoryItemEditor open={editorOpen} onOpenChange={setEditorOpen} onSubmit={handleSubmit} />
  );

  if (opened) {
    return (
      <>
        {actionError && (
          <p role="alert" className="mb-3 text-body-sm text-danger">
            {actionError}
          </p>
        )}
        <MemoryDetailView
          item={opened}
          onBack={() => setOpenedId(null)}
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
        {dialogs}
      </>
    );
  }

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

      <section className="flex flex-1 flex-col gap-3">
        <div className="flex items-center justify-between gap-2">
          <h3 id="saved-memories-title" className="text-body font-medium text-text-1">
            {localize("memory.list_title")}
            {items.length > 0 && <span className="ml-1 text-text-3">{items.length}</span>}
          </h3>
          <div className="flex items-center gap-2">
            <Button
              size="small"
              variant="text"
              color="danger"
              disabled={!items.length}
              onClick={() => setConfirmClear(true)}
            >
              {localize("memory.clear")}
            </Button>
            <Button size="small" variant="outlined" onClick={openEditor}>
              {localize("memory.add")}
            </Button>
          </div>
        </div>

        {actionError && (
          <p role="alert" className="text-body-sm text-danger">
            {actionError}
          </p>
        )}

        {itemsQuery.isError ? (
          <div className="flex items-center gap-2 py-8 text-body-sm text-text-3">
            {localize("memory.load_failed")}
            <Button size="small" variant="link" onClick={() => itemsQuery.refetch()}>
              {localize("memory.retry")}
            </Button>
          </div>
        ) : itemsQuery.isLoading ? null : items.length === 0 ? (
          <MemoryEmptyState title={localize("memory.empty")} />
        ) : (
          <Table
            aria-labelledby="saved-memories-title"
            className="min-w-[320px] table-fixed text-body text-text-1"
            style={SEARCH_RESULT_HIGHLIGHT_STYLE}
            wrapperClassName="scrollbar-os"
          >
            <TableHeader className="bg-fill-1 [&_tr]:border-0">
              <TableRow className="border-0 hover:bg-transparent">
                <TableHead scope="col" className="h-11 px-2 text-text-1 md:px-4">
                  {localize("memory.field.content")}
                </TableHead>
                <TableHead scope="col" className="h-11 w-28 px-2 text-text-1 md:px-4">
                  {localize("memory.field.type")}
                </TableHead>
                <TableHead scope="col" className="h-11 w-32 whitespace-nowrap px-2 text-text-1 md:px-4">
                  {localize("memory.updated_at")}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {groupMemoryItems(items).flatMap((group) => group.items).map((item) => (
                <TableRow
                  key={item.id}
                  ref={item.id === highlightedItemId ? highlightedRow : undefined}
                  className={cn("border-0 even:bg-fill-1/60 hover:bg-fill-2", item.id === highlightedItemId && SEARCH_RESULT_HIGHLIGHT_CLASS_NAME)}
                >
                  <TableCell className="px-2 py-0 md:px-4">
                    <button
                      type="button"
                      className="block min-h-11 w-full cursor-pointer truncate rounded-sm text-left hover:text-blue-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-500"
                      onClick={() => {
                        setActionError("");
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
        )}
      </section>

      {dialogs}

      <Modal
        open={confirmClear}
        onOpenChange={setConfirmClear}
        size="small"
        closable={false}
        title={localize("memory.clear_confirm_title")}
        description={localize("memory.clear_confirm_desc")}
        submitting={clearMutation.isLoading}
        footer={
          <>
            <Button variant="outlined" onClick={() => setConfirmClear(false)} disabled={clearMutation.isLoading}>
              {localize("memory.cancel")}
            </Button>
            <Button color="danger" loading={clearMutation.isLoading} onClick={() => clearMutation.mutate()}>
              {localize("memory.clear_confirm_ok")}
            </Button>
          </>
        }
      />
    </div>
  );
}
