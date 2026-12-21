import { useEffect, useRef, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import {
    listRecycleBin,
    mutateRecycleBin,
    RECYCLE_BATCH_LIMIT,
    type RecycleAction,
    type RecycleItem,
    type RecycleListFilters,
    type RecycleStatus,
} from "~/api/knowledgeRecycleBin";
import { ActionMenuContent, ActionMenuItem } from "~/components/ActionMenu";
import { FolderIcon } from "~/components/icons";
import { Button, Checkbox, SearchInput, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "~/components/ui";
import { DropdownMenu, DropdownMenuTrigger } from "~/components/ui/DropdownMenu";
import { useLocalize } from "~/hooks";
import { useAuthContext } from "~/hooks/AuthContext";
import { useConfirm, useToastContext } from "~/Providers";
import { extractApiErrorMessage } from "~/utils/apiStatusError";
import { formatBytes } from "~/utils/files";
import { cn } from "~/utils";
import { useFileChangeApproval } from "../hooks/useFileChangeApproval";
import { FileChangeApprovalDetail } from "./FileChangeApprovalDetail";
import { LoadMore } from "./LoadMore";

interface KnowledgeRecycleBinProps {
    spaceId: string;
    spaceName: string;
    onBack: () => void;
    onChanged: () => void;
}

const sortOptions = [
    { value: "delete_time", label: "com_knowledge.recycle.deleted_at" },
    { value: "file_name", label: "com_knowledge.sort_by_name_label" },
    { value: "file_type", label: "com_knowledge.sort_by_type_label" },
    { value: "file_size", label: "com_knowledge.sort_by_size_label" },
] as const;

const lockedStatuses: ReadonlySet<RecycleStatus> = new Set(["deleting", "restore_pending", "restoring", "purging"]);

const statusLabels: Record<RecycleStatus, string> = {
    deleting: "com_knowledge.recycle.deleting",
    trashed: "com_knowledge.recycle.trashed",
    restore_pending: "com_knowledge.recycle.restore_pending",
    restoring: "com_knowledge.recycle.restoring",
    purging: "com_knowledge.recycle.purging",
    purge_failed: "com_knowledge.recycle.purge_failed",
};

function canSelect(item: RecycleItem) {
    return !lockedStatuses.has(item.status) && (item.can_restore || item.can_purge);
}

function daysRemaining(value: string | null | undefined, now: number) {
    if (!value) return undefined;
    const deadline = Date.parse(value);
    if (!Number.isFinite(deadline)) return undefined;
    return Math.max(0, Math.ceil((deadline - now) / 86_400_000));
}

function formatDeletionDate(value?: string | null) {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toLocaleString() : "—";
}

function getRestoreBlockLabel(reason?: string | null) {
    switch (reason) {
        case "original_parent_missing":
            return "com_knowledge.recycle.original_parent_missing";
        case "original_parent_trashed":
            return "com_knowledge.recycle.original_parent_trashed";
        case "expired":
            return "com_knowledge.recycle.expired";
        default:
            return;
    }
}

interface RecycleRowProps {
    item: RecycleItem;
    now: number;
    checked: boolean;
    busy: boolean;
    onSelect: (item: RecycleItem, checked: boolean) => void;
    onReview: (requestId: number) => void;
    onRestore: (item: RecycleItem) => void;
    onPurge: (item: RecycleItem) => void;
}

function RecycleRow({ item, now, checked, busy, onSelect, onReview, onRestore, onPurge }: RecycleRowProps) {
    const localize = useLocalize();
    const remaining = daysRemaining(item.expire_time, now);
    const expired = item.status === "trashed" && !item.can_restore && remaining === 0;
    const restoreBlock = getRestoreBlockLabel(item.restore_block_reason ?? (expired ? "expired" : undefined));
    const errorLabel = item.status === "purge_failed"
        ? "com_knowledge.recycle.purge_failed"
        : item.status === "trashed" && item.error_message
            ? "com_knowledge.recycle.restore_failed"
            : undefined;
    const rowHint = restoreBlock ?? errorLabel;
    const locked = lockedStatuses.has(item.status);
    const reviewId = item.status === "restore_pending" ? item.restore_approval_request_id : undefined;
    const FileIcon = item.file_type === 0 ? FolderIcon : Outlined.File;
    return (
        <TableRow data-state={checked ? "selected" : undefined} className="border-border-base hover:bg-fill-1">
            <TableCell className="w-10 px-2 py-2">
                <Checkbox
                    aria-label={item.file_name}
                    checked={checked}
                    disabled={busy || !canSelect(item)}
                    onCheckedChange={(value) => onSelect(item, value === true)}
                />
            </TableCell>
            <TableCell className="min-w-0 px-2 py-2">
                <div className="flex min-w-0 items-start gap-2">
                    <FileIcon className="mt-0.5 size-4 shrink-0 text-text-3" />
                    <div className="min-w-0">
                        <div className="truncate text-body-sm text-text-1" title={item.file_name}>
                            {item.file_name}
                        </div>
                        {item.parent_path && (
                            <div className="truncate text-caption text-text-3" title={item.parent_path}>
                                {item.parent_path}
                            </div>
                        )}
                        {rowHint && (
                            <div className="text-caption text-text-3">{localize(rowHint)}</div>
                        )}
                        <div className="text-caption text-text-3 md:hidden">
                            {formatDeletionDate(item.delete_time)}
                            {item.deleter_name && <span> · {item.deleter_name}</span>}
                            {remaining !== undefined && (
                                <span> · {localize("com_knowledge.recycle.days_left", { count: remaining })}</span>
                            )}
                        </div>
                    </div>
                </div>
            </TableCell>
            <TableCell className="hidden whitespace-nowrap px-2 py-2 text-caption text-text-3 md:table-cell">
                {formatDeletionDate(item.delete_time)}
            </TableCell>
            <TableCell className="hidden max-w-32 truncate px-2 py-2 text-body-sm text-text-2 md:table-cell">
                {item.deleter_name || "—"}
            </TableCell>
            <TableCell className="hidden whitespace-nowrap px-2 py-2 text-body-sm text-text-2 lg:table-cell">
                {item.file_size == null ? "—" : formatBytes(item.file_size, 1, true)}
            </TableCell>
            <TableCell className="hidden whitespace-nowrap px-2 py-2 text-caption text-text-3 md:table-cell">
                {remaining === undefined ? "—" : localize("com_knowledge.recycle.days_left", { count: remaining })}
            </TableCell>
            <TableCell className="px-2 py-2 text-right">
                {reviewId != null ? (
                    <Button size="small" color="primary" variant="text" disabled={busy} onClick={() => onReview(reviewId)}>
                        {localize("com_knowledge.file_change_pending_approver")}
                    </Button>
                ) : locked || (!item.can_restore && !item.can_purge) ? (
                    <span className="text-caption text-text-3">{localize(statusLabels[item.status])}</span>
                ) : (
                    <div className="flex flex-wrap justify-end">
                        {item.can_restore && !restoreBlock && (
                            <Button
                                size="small"
                                color="primary"
                                variant="text"
                                disabled={busy}
                                onClick={() => onRestore(item)}
                            >
                                {localize("com_knowledge.recycle.restore")}
                            </Button>
                        )}
                        {item.can_purge && (
                            <Button
                                size="small"
                                color="danger"
                                variant="text"
                                disabled={busy}
                                onClick={() => onPurge(item)}
                            >
                                {localize(item.status === "purge_failed" ? "com_knowledge.recycle.retry_purge" : "com_knowledge.recycle.purge")}
                            </Button>
                        )}
                    </div>
                )}
            </TableCell>
        </TableRow>
    );
}

export function KnowledgeRecycleBin({ spaceId, spaceName, onBack, onChanged }: KnowledgeRecycleBinProps) {
    const localize = useLocalize();
    const confirm = useConfirm();
    const { showToast } = useToastContext();
    const { user } = useAuthContext();
    const [input, setInput] = useState("");
    const [filters, setFilters] = useState<RecycleListFilters>({ sort_by: "delete_time", sort_order: "desc" });
    const [selected, setSelected] = useState<Set<number>>(() => new Set());
    const [busy, setBusy] = useState(false);
    const actionActive = useRef(false);
    const processingIds = useRef(new Set<number>());
    const [deleters, setDeleters] = useState<Map<number, string>>(() => new Map());

    const query = useInfiniteQuery({
        queryKey: ["knowledge-recycle-bin", spaceId, user?.id, filters],
        queryFn: async ({ pageParam, signal }) => {
            const page = await listRecycleBin(spaceId, filters, pageParam as string | undefined, signal);
            return { ...page, receivedAt: performance.now() };
        },
        getNextPageParam: (page) => page.has_more ? page.next_cursor || undefined : undefined,
        refetchInterval: (data) => {
            const visibleItems = data?.pages.flatMap((page) => page.data) ?? [];
            if (visibleItems.some((item) => item.status !== "restore_pending" && lockedStatuses.has(item.status))) return 5000;
            return visibleItems.some((item) => item.status === "restore_pending") ? 15000 : false;
        },
        refetchOnWindowFocus: "always",
        onSuccess: (data) => {
            const next = new Set(data.pages.flatMap((page) => page.data)
                .filter((item) => lockedStatuses.has(item.status))
                .map((item) => item.resource_id));
            const finished = [...processingIds.current].some((id) => !next.has(id));
            processingIds.current = next;
            if (finished) onChanged();
        },
    });
    const approval = useFileChangeApproval({
        spaceId,
        loadPendingUploads: false,
        onFormalFilesRefresh: async () => { await query.refetch(); },
    });

    async function handleDecision(requestId: number, action: "approve" | "reject") {
        if (approval.deciding || approval.detail?.action !== "restore") return;
        try {
            await approval.decide({ requestId, action });
            approval.closeDetail();
            showToast({ message: localize("com_approval_toast_success"), status: "success" });
        } catch {
            showToast({ message: localize("com_approval_toast_failed"), status: "warning" });
        }
    }

    const items = query.isError ? [] : query.data?.pages.flatMap((page) => page.data) ?? [];
    const latestPage = query.data?.pages.at(-1);
    const serverTime = Date.parse(latestPage?.server_time ?? "");
    const now = latestPage && Number.isFinite(serverTime)
        ? serverTime + Math.max(0, performance.now() - latestPage.receivedAt)
        : Date.now();
    useEffect(() => {
        const data = query.data;
        if (!data) return;
        setDeleters((previous) => {
            const next = new Map(previous);
            for (const page of data.pages) {
                for (const item of page.data) {
                    if (item.deleter_id != null && item.deleter_name) {
                        next.set(item.deleter_id, item.deleter_name);
                    }
                }
            }
            return next;
        });
    }, [query.data]);
    useEffect(() => {
        if (query.isError) {
            setDeleters(new Map());
            setSelected(new Set());
        }
    }, [query.isError]);
    const selectable = items.filter(canSelect);
    const selection = selectable.filter((item) => selected.has(item.resource_id));
    const restoreIds = selection.filter((item) => item.can_restore && !item.restore_block_reason).map((item) => item.resource_id);
    const purgeIds = selection.filter((item) => item.can_purge).map((item) => item.resource_id);
    const allSelected = selectable.length > 0 && selection.length === Math.min(selectable.length, RECYCLE_BATCH_LIMIT);

    function handleFilters(next: Partial<RecycleListFilters>) {
        processingIds.current = new Set();
        setSelected(new Set());
        setFilters((previous) => ({ ...previous, ...next }));
    }

    function showLimit() {
        showToast({ message: localize("com_knowledge.recycle.limit", { count: RECYCLE_BATCH_LIMIT }), status: "warning" });
    }

    function handleSelect(item: RecycleItem, checked: boolean) {
        if (checked && !selected.has(item.resource_id) && selection.length >= RECYCLE_BATCH_LIMIT) {
            showLimit();
            return;
        }
        const next = new Set(selection.map((row) => row.resource_id));
        if (checked) next.add(item.resource_id);
        else next.delete(item.resource_id);
        setSelected(next);
    }

    function handleSelectAll() {
        if (allSelected) {
            setSelected(new Set());
            return;
        }
        if (selectable.length > RECYCLE_BATCH_LIMIT) showLimit();
        setSelected(new Set(selectable.slice(0, RECYCLE_BATCH_LIMIT).map((item) => item.resource_id)));
    }

    async function handleMutation(action: RecycleAction, ids: number[] = []) {
        if (actionActive.current) return;
        actionActive.current = true;
        try {
            const restoring = action === "restore";
            const title = localize(`com_knowledge.recycle.${action}`);
            const approved = await confirm({
                title,
                description: localize(`com_knowledge.recycle.${action}_confirm`, { count: ids.length }),
                confirmText: title,
                variant: restoring ? "default" : "destructive",
            });
            if (!approved) return;
            setBusy(true);
            const { items: results } = await mutateRecycleBin(spaceId, action, ids);
            const completed = results.filter((item) => item.decision === "direct").length;
            const processing = results.filter((item) => item.decision === "queued" || item.decision === "pending").length;
            const rejected = results.filter((item) => item.decision === "invalid");
            const summary = localize("com_knowledge.recycle.result", { completed, processing, failed: rejected.length });
            setSelected(new Set());
            onChanged();
            await query.refetch();
            if (rejected.length > 0) {
                await confirm({
                    title: summary,
                    description: rejected.find((item) => item.error_message)?.error_message,
                    hideCancel: true,
                });
            } else {
                showToast({ message: summary, status: "success" });
            }
        } catch (error) {
            showToast({
                message: extractApiErrorMessage(error) || localize("com_knowledge.recycle.operation_failed"),
                status: "error",
            });
            await query.refetch();
        } finally {
            actionActive.current = false;
            setBusy(false);
        }
    }

    const selectedSort = sortOptions.find(({ value }) => value === filters.sort_by) ?? sortOptions[0];
    const selectedDeleter = filters.deleter_id == null ? undefined : deleters.get(filters.deleter_id);
    const documentTypeLabel = filters.file_type === 0 ? "folder" : filters.file_type === 1 ? "file" : "document_type";
    const filtered = Boolean(filters.keyword || filters.deleter_id != null || filters.file_type != null);

    return (
        <section className="flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
            <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border-base px-4 py-3">
                <div className="flex min-w-0 items-center gap-2">
                    <Button color="default" variant="text" onClick={onBack}>
                        <Outlined.ArrowLeft />
                        {spaceName}
                    </Button>
                    <h1 className="truncate text-h4 text-text-1">{localize("com_knowledge.recycle.title")}</h1>
                </div>
                {items.some((item) => !lockedStatuses.has(item.status) && item.can_purge) && (
                    <Button color="danger" variant="outlined" disabled={busy} onClick={() => void handleMutation("clear")}>
                        {localize("com_knowledge.recycle.clear")}
                    </Button>
                )}
            </header>
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border-base px-4 py-3">
                <SearchInput
                    className="w-full sm:w-52"
                    aria-label={localize("com_knowledge.recycle.search")}
                    placeholder={localize("com_knowledge.recycle.search")}
                    value={input}
                    onChange={(event) => {
                        setInput(event.target.value);
                        if (!event.target.value) handleFilters({ keyword: undefined });
                    }}
                    onSearch={(value) => handleFilters({ keyword: value.trim() || undefined })}
                />
                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <Button color="default" variant="outlined">
                            {localize(`com_knowledge.recycle.${documentTypeLabel}`)}
                            <Outlined.Down />
                        </Button>
                    </DropdownMenuTrigger>
                    <ActionMenuContent align="start">
                        <ActionMenuItem label={localize("com_knowledge.recycle.all_types")} onClick={() => handleFilters({ file_type: undefined })} />
                        <ActionMenuItem label={localize("com_knowledge.recycle.folder")} onClick={() => handleFilters({ file_type: 0 })} />
                        <ActionMenuItem label={localize("com_knowledge.recycle.file")} onClick={() => handleFilters({ file_type: 1 })} />
                    </ActionMenuContent>
                </DropdownMenu>
                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <Button color="default" variant="outlined" disabled={deleters.size === 0 && filters.deleter_id == null}>
                            {selectedDeleter ?? localize("com_knowledge.recycle.deleter")}
                            <Outlined.Down />
                        </Button>
                    </DropdownMenuTrigger>
                    <ActionMenuContent align="start">
                        <ActionMenuItem label={localize("com_knowledge.recycle.all_deleters")} onClick={() => handleFilters({ deleter_id: undefined })} />
                        {[...deleters].sort(([, left], [, right]) => left.localeCompare(right)).map(([id, name]) => (
                            <ActionMenuItem key={id} label={name} onClick={() => handleFilters({ deleter_id: id })} />
                        ))}
                    </ActionMenuContent>
                </DropdownMenu>
                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <Button color="default" variant="outlined">
                            {localize(selectedSort.label)}
                            <span aria-hidden>{filters.sort_order === "desc" ? "↓" : "↑"}</span>
                        </Button>
                    </DropdownMenuTrigger>
                    <ActionMenuContent align="start">
                        {sortOptions.map((option) => (
                            <ActionMenuItem
                                key={option.value}
                                label={localize(option.label)}
                                onClick={() => handleFilters({
                                    sort_by: option.value,
                                    sort_order: filters.sort_by === option.value && filters.sort_order === "desc" ? "asc" : "desc",
                                })}
                            />
                        ))}
                    </ActionMenuContent>
                </DropdownMenu>
                {selection.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="text-caption text-text-3">{localize("com_knowledge.recycle.selected", { count: selection.length })}</span>
                        {restoreIds.length > 0 && (
                            <Button variant="filled" disabled={busy} onClick={() => void handleMutation("restore", restoreIds)}>
                                {localize("com_knowledge.recycle.restore")}
                            </Button>
                        )}
                        {purgeIds.length > 0 && (
                            <Button color="danger" variant="text" disabled={busy} onClick={() => void handleMutation("purge", purgeIds)}>
                                {localize("com_knowledge.recycle.purge")}
                            </Button>
                        )}
                    </div>
                )}
            </div>
            <div className={cn("min-h-0 flex-1 overflow-auto", !items.length && "flex items-center justify-center p-4")}>
                {query.isError && (
                    <div className="flex flex-col items-center gap-2">
                        <p role="status" className="text-body-sm text-text-3">{localize("com_list_load_failed")}</p>
                        <Button color="default" variant="outlined" onClick={() => void query.refetch()}>{localize("com_knowledge.retry")}</Button>
                    </div>
                )}
                {!query.isError && !items.length && query.isLoading && (
                    <p role="status" className="text-body-sm text-text-3">{localize("com_list_loading_more")}</p>
                )}
                {!query.isError && !items.length && !query.isLoading && (
                    <p role="status" className="text-body-sm text-text-3">
                        {localize(filtered ? "com_knowledge.recycle.no_matches" : "com_knowledge.recycle.empty")}
                    </p>
                )}
                {items.length > 0 && (
                    <Table className="table-fixed text-body-sm" wrapperClassName="overflow-visible">
                        <TableHeader>
                            <TableRow className="border-border-base">
                                <TableHead className="w-10 px-2">
                                    <Checkbox
                                        aria-label={localize("com_knowledge.recycle.select_all")}
                                        checked={allSelected ? true : selection.length ? "indeterminate" : false}
                                        disabled={busy || !selectable.length}
                                        onCheckedChange={handleSelectAll}
                                    />
                                </TableHead>
                                <TableHead className="px-2">{localize("com_knowledge.sort_by_name_label")}</TableHead>
                                <TableHead className="hidden w-36 px-2 md:table-cell">{localize("com_knowledge.recycle.deleted_at")}</TableHead>
                                <TableHead className="hidden w-28 px-2 md:table-cell">{localize("com_knowledge.recycle.deleter")}</TableHead>
                                <TableHead className="hidden w-24 px-2 lg:table-cell">{localize("com_knowledge.sort_by_size_label")}</TableHead>
                                <TableHead className="hidden w-24 px-2 md:table-cell">{localize("com_knowledge.recycle.expiry")}</TableHead>
                                <TableHead className="w-24 px-2 text-right md:w-36">{localize("com_knowledge_operation")}</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {items.map((item) => (
                                <RecycleRow
                                    key={item.resource_id}
                                    item={item}
                                    now={now}
                                    checked={selected.has(item.resource_id) && canSelect(item)}
                                    busy={busy}
                                    onSelect={handleSelect}
                                    onReview={approval.openDetail}
                                    onRestore={(row) => void handleMutation("restore", [row.resource_id])}
                                    onPurge={(row) => void handleMutation("purge", [row.resource_id])}
                                />
                            ))}
                        </TableBody>
                    </Table>
                )}
                {query.hasNextPage && !query.isError && (
                    <LoadMore
                        onLoad={() => void query.fetchNextPage()}
                        loading={query.isFetchingNextPage}
                        disabled={query.isFetching}
                        loadingText={localize("com_list_loading_more")}
                    />
                )}
            </div>
            <FileChangeApprovalDetail
                open={approval.detailRequestId != null}
                onOpenChange={(open) => { if (!open && !approval.deciding) approval.closeDetail(); }}
                detail={approval.detail?.action === "restore" ? approval.detail : undefined}
                loading={approval.detailLoading}
                approving={approval.deciding}
                onApprove={(id) => void handleDecision(id, "approve")}
                onReject={(id) => void handleDecision(id, "reject")}
            />
        </section>
    );
}
