import { useEffect, useRef, useState } from "react";
import { NoPermissionIllustration } from "~/components/illustrations";
import { ChevronRight, X } from "lucide-react";
import { Sheet, SheetContent } from "~/components/ui/Sheet";
import { useToastContext } from "~/Providers";
import { NotificationSeverity } from "~/common";
import { FileCard } from "./SpaceDetail/FileCard";
import { PreviewFolderListState, PreviewSpaceHeader } from "./KnowledgeSpacePreviewParts";
import {
    KnowledgeFile,
    KnowledgeSpace,
    SPACE_CHILDREN_STATUS_SUCCESS_ONLY,
    SpaceRole,
    VisibilityType,
    getJoinedSpacesApi,
    getSpaceChildrenApi,
    getSpaceInfoApi,
    subscribeSpaceApi,
} from "~/api/knowledge";
import { cn } from "~/utils";
import { LoadingIcon } from "~/components/ui/icon/Loading";
import { useLocalize, usePrefersMobileLayout, useScrollRevealRef } from "~/hooks";
import { useEffectiveQuota } from "~/hooks/useEffectiveQuota";

interface KnowledgeSpacePreviewDrawerProps {
    spaceId: string | undefined;
    fromSquare?: boolean;
    initialSpace?: KnowledgeSpace | null;
    open: boolean;
    onOpenChange: (open: boolean) => void;
    /** Notify parent to sync square card status */
    onSquareStatusChange?: (spaceId: string, status: "join" | "joined" | "pending" | "rejected") => void;
}

type PreviewStatus = "none" | "joined" | "pending" | "rejected";

function getPreviewStatus(space: KnowledgeSpace | null, fromSquare: boolean): PreviewStatus {
    if (!space) return "none";
    if (fromSquare) {
        const membership = space.membershipStatus ?? space.squareStatus;
        if (membership === "subscribed" || membership === "joined") return "joined";
        if (membership === "pending" || membership === "rejected") return membership;
        return "none";
    }
    const subscription = (space.subscriptionStatus ?? space.squareStatus ?? "").toLowerCase();
    if (subscription === "rejected") return "rejected";
    if (space.isPending || subscription === "pending") return "pending";
    if (space.isFollowed || subscription === "subscribed" || subscription === "joined") return "joined";
    return "none";
}

function getPreviewFileStatusFilter(role: SpaceRole | undefined) {
    // Non-managers preview parsed files only.
    return role === SpaceRole.CREATOR || role === SpaceRole.ADMIN
        ? undefined
        : SPACE_CHILDREN_STATUS_SUCCESS_ONLY;
}

export function KnowledgeSpacePreviewDrawer({
    spaceId,
    fromSquare = false,
    initialSpace = null,
    open,
    onOpenChange,
    onSquareStatusChange,
}: KnowledgeSpacePreviewDrawerProps) {
    const localize = useLocalize();
    const isH5 = usePrefersMobileLayout();
    const spacePreviewScrollRevealRef = useScrollRevealRef<HTMLDivElement>();
    const { showToast } = useToastContext();
    const { isOverQuota } = useEffectiveQuota();

    const [space, setSpace] = useState<KnowledgeSpace | null>(null);
    const status = getPreviewStatus(space, fromSquare);
    const [subscribing, setSubscribing] = useState(false);
    const [filesPreview, setFilesPreview] = useState<KnowledgeFile[]>([]);
    // Bumped on every drawer open. The file-list effect below keys on values derived from
    // `space`/`status`; reopening the SAME space leaves those primitives unchanged, so the
    // effect would not re-run and the cleared list would never reload. This token forces a
    // fresh fetch on each open.
    const [filesReloadKey, setFilesReloadKey] = useState(0);
    const [childrenTotal, setChildrenTotal] = useState(0);
    const [loadingChildrenMore, setLoadingChildrenMore] = useState(false);
    // Track the first page separately from pagination, so failures never look empty.
    const [filesLoadState, setFilesLoadState] = useState<"loading" | "ready" | "error">("loading");
    // Guards against out-of-order responses when the effect re-fires (space /
    // folder switch) while a previous first-page request is still pending.
    const filesRequestSeqRef = useRef(0);
    // F027: cursor for the next page of `getSpaceChildrenApi`. null on first
    // page (and after a parent/space switch). Backend `next_cursor` advances
    // it as the user scrolls.
    const preview_next_cursor_ref = useRef<string | null>(null);
    const [loadingSpace, setLoadingSpace] = useState(false);
    const [spaceReloadKey, setSpaceReloadKey] = useState(0);
    const [parentStack, setParentStack] = useState<string[]>([]);
    const [parentNameStack, setParentNameStack] = useState<string[]>([]);
    const currentParentId = parentStack.length > 0 ? parentStack[parentStack.length - 1] : undefined;
    const initialSpaceRef = useRef<KnowledgeSpace | null>(initialSpace);
    const onOpenChangeRef = useRef(onOpenChange);
    const localizeRef = useRef(localize);
    const showToastRef = useRef(showToast);

    useEffect(() => {
        initialSpaceRef.current = initialSpace;
    }, [initialSpace]);

    useEffect(() => {
        onOpenChangeRef.current = onOpenChange;
    }, [onOpenChange]);

    useEffect(() => {
        localizeRef.current = localize;
    }, [localize]);

    useEffect(() => {
        showToastRef.current = showToast;
    }, [showToast]);

    useEffect(() => {
        if (!open || !spaceId) return;
        let cancelled = false;
        const initial = initialSpaceRef.current;
        const fallbackSpace = initial?.id === spaceId ? initial : null;

        setLoadingSpace(true);
        setFilesLoadState("loading");
        setSpace(fallbackSpace);
        setFilesPreview([]);
        setChildrenTotal(0);
        setParentStack([]);
        setParentNameStack([]);
        setLoadingChildrenMore(false);
        setFilesReloadKey(k => k + 1);

        getSpaceInfoApi(spaceId)
            .then(info => {
                if (!cancelled) setSpace(info);
            })
            .catch(() => {
                if (cancelled) return;
                console.warn("[KnowledgeSpacePreviewDrawer] load space info failed", { spaceId });
                if (fallbackSpace) return;
                showToastRef.current({
                    message: localizeRef.current("com_knowledge.space_invalid_or_deleted"),
                    severity: NotificationSeverity.WARNING,
                });
                onOpenChangeRef.current(false);
            })
            .finally(() => {
                if (!cancelled) setLoadingSpace(false);
            });
        return () => { cancelled = true; };
    }, [open, spaceId, spaceReloadKey]);

    const isPublic = space?.visibility === VisibilityType.PUBLIC;
    const isApproval = space?.visibility === VisibilityType.APPROVAL;
    const spaceRole = space?.role;
    const isOwnerOrAdmin = spaceRole === SpaceRole.CREATOR || spaceRole === SpaceRole.ADMIN;
    const hasVisibleAccess = space?.actions?.includes("visible") === true;
    const isReleasedPublic = isPublic && space?.isReleased === true;
    const publicPreview = isReleasedPublic && !hasVisibleAccess;
    // Square approval previews require membership as well as effective access.
    const canViewFiles = space?.id === spaceId && (
        isReleasedPublic || (isPublic && hasVisibleAccess) ||
        (fromSquare && isApproval
            ? space?.membershipStatus === "subscribed" && hasVisibleAccess
            : isOwnerOrAdmin || (status === "joined" && (!isApproval || hasVisibleAccess)))
    );

    const canLoadFiles = canViewFiles && !(isPublic && loadingSpace);

    // Load file preview list for spaces that are visible to the current user
    useEffect(() => {
        if (!open || !spaceId || !canLoadFiles) {
            filesRequestSeqRef.current += 1;
            setFilesPreview([]);
            setChildrenTotal(0);
            setFilesLoadState("loading");
            return;
        }

        // Reset + initial load
        const requestSeq = ++filesRequestSeqRef.current;
        setFilesPreview([]);
        setChildrenTotal(0);
        setLoadingChildrenMore(false);
        setFilesLoadState("loading");
        // F027: reset cursor so the first request after a parent/space switch
        // fetches page 1 (cursor=null) instead of inheriting a stale token.
        preview_next_cursor_ref.current = null;

        const fileStatusFilter = publicPreview ? undefined : getPreviewFileStatusFilter(spaceRole);
        getSpaceChildrenApi({
            space_id: spaceId,
            publicPreview,
            ...(currentParentId ? { parent_id: currentParentId } : {}),
            // F027: first page = no cursor.
            page_size: 20,
            ...(fileStatusFilter ? { file_status: fileStatusFilter } : {}),
        })
            .then(res => {
                if (requestSeq !== filesRequestSeqRef.current) return;
                setFilesPreview(res.data);
                // F027: derive a count surrogate from `has_more` since `total`
                // is gone (used only to decide "load more" visibility).
                setChildrenTotal(res.has_more ? res.data.length + 1 : res.data.length);
                preview_next_cursor_ref.current = res.next_cursor ?? null;
                setFilesLoadState("ready");
            })
            .catch(() => {
                if (requestSeq !== filesRequestSeqRef.current) return;
                setFilesPreview([]);
                setChildrenTotal(0);
                setFilesLoadState("error");
            });
    }, [open, spaceId, spaceRole, currentParentId, filesReloadKey, canLoadFiles, publicPreview]);

    const loadMoreChildren = async () => {
        if (!space || !canLoadFiles) return;
        if (loadingChildrenMore) return;
        if (filesPreview.length >= childrenTotal) return;

        const requestSeq = filesRequestSeqRef.current;
        setLoadingChildrenMore(true);
        try {
            const fileStatusFilter = publicPreview ? undefined : getPreviewFileStatusFilter(spaceRole);
            const res = await getSpaceChildrenApi({
                space_id: space.id,
                publicPreview,
                ...(currentParentId ? { parent_id: currentParentId } : {}),
                // F027: page-number replaced by `cursor` from previous response.
                cursor: preview_next_cursor_ref.current,
                page_size: 20,
                ...(fileStatusFilter ? { file_status: fileStatusFilter } : {}),
            });
            if (requestSeq !== filesRequestSeqRef.current) return;
            setFilesPreview(prev => [...prev, ...res.data]);
            // F027: surrogate total derived from accumulated rows + has_more
            // (1-row sentinel so the "load more" UI stays visible).
            const newRowCount = filesPreview.length + res.data.length;
            setChildrenTotal(res.has_more ? newRowCount + 1 : newRowCount);
            preview_next_cursor_ref.current = res.next_cursor ?? null;
        } catch {
            // ignore
        } finally {
            if (requestSeq === filesRequestSeqRef.current) setLoadingChildrenMore(false);
        }
    };

    const goToParentDepth = (depth: number) => {
        // depth=0 => 全部文件（根目录/未传 parent_id）
        setParentStack((prev) => prev.slice(0, depth));
        setParentNameStack((prev) => prev.slice(0, depth));
    };

    const handlePreviewFile = (fileId: string) => {
        if (!space) return;
        const file = filesPreview.find((f) => f.id === fileId);
        const fileName = file?.name || localize("com_knowledge.unknown_file");
        const ext = fileName.split(".").pop()?.toLowerCase() || "";
        const url = `${__APP_ENV__.BASE_URL}/knowledge/file/${fileId}?name=${encodeURIComponent(fileName)}&type=${encodeURIComponent(ext)}&spaceId=${encodeURIComponent(space.id)}`;
        window.open(url, "_blank");
    };

    const handleClickAction = () => {
        if (!space || space.id !== spaceId) return;

        if (status === "joined" || status === "pending") return;
        if (subscribing) return;

        (async () => {
            setSubscribing(true);

            try {
                try {
                    const joinedSpaces = await getJoinedSpacesApi();
                    if (isOverQuota("knowledge_space_subscribe", joinedSpaces.length)) {
                        showToast({
                            message: localize("com_knowledge.join_space_limit_reached_50"),
                            severity: NotificationSeverity.WARNING,
                        });
                        return;
                    }
                } catch {
                    // If the limit check fails, fall back to existing behavior.
                }

                const result = await subscribeSpaceApi(space.id);
                const nextUiStatus: "joined" | "pending" = result.status === "subscribed" ? "joined" : "pending";
                setSpace((prev) =>
                    prev?.id === space.id
                        ? {
                              ...prev,
                              squareStatus: nextUiStatus,
                              membershipStatus: result.status,
                              subscriptionStatus: result.status,
                              isFollowed: nextUiStatus === "joined",
                              isPending: nextUiStatus === "pending",
                          }
                        : prev
                );
                onSquareStatusChange?.(String(space.id), nextUiStatus);
                if (nextUiStatus === "joined") {
                    if (isApproval) setSpaceReloadKey(key => key + 1);
                    showToast({ message: localize("com_knowledge.join_success"), severity: NotificationSeverity.SUCCESS });
                } else {
                    showToast({ message: localize("com_knowledge.subscribe_apply_sent"), severity: NotificationSeverity.SUCCESS });
                }
            } catch (e) {
                const code = (e as any)?.status_code;
                const rawMessage =
                    (e as any)?.message ||
                    (e as any)?.status_message ||
                    "";

                // Backend errcode 18032: SpaceSubscribeLimitError (join limit reached)
                if (code === 18032) {
                    showToast({ message: localize("com_knowledge.join_space_limit_reached_50"), severity: NotificationSeverity.WARNING });
                } else {
                    const message =
                        rawMessage ||
                        localize("com_knowledge.operation_failed_retry");
                    showToast({ message, severity: NotificationSeverity.WARNING });
                }
            } finally {
                setSubscribing(false);
            }
        })();
    };

    const getButtonConfig = () => {
        if (status === "joined") return { label: localize("com_knowledge.joined"), variant: "secondary" as const, disabled: true };
        if (status === "pending") return { label: localize("com_knowledge.pending"), variant: "secondary" as const, disabled: true };
        if (status === "rejected") return { label: localize("com_knowledge.reapply"), variant: "outline" as const, disabled: subscribing };
        if (isPublic) return { label: localize("com_knowledge.join"), variant: "default" as const, disabled: subscribing };
        return { label: localize("com_knowledge.join"), variant: "outline" as const, disabled: subscribing };
    };

    const btn = getButtonConfig();

    return (
        <Sheet open={open} onOpenChange={onOpenChange}>
            <SheetContent
                side="right"
                className={cn(
                    "flex h-full min-h-0 flex-col overflow-hidden p-0 px-12 w-[1000px] sm:max-w-[1000px]",
                    "touch-mobile:inset-0 touch-mobile:left-0 touch-mobile:top-0 touch-mobile:h-dvh touch-mobile:w-[var(--bs-vw,100vw)] touch-mobile:max-w-none touch-mobile:translate-x-0 touch-mobile:translate-y-0 touch-mobile:px-4"
                )}
                hideClose
            >
                {!isH5 ? (
                    <button
                        type="button"
                        aria-label={localize("com_knowledge.collapse_drawer")}
                        onClick={() => onOpenChange(false)}
                        className="absolute left-1 top-1/2 z-20 flex h-16 w-6 -translate-y-1/2 items-center justify-center bg-white text-text-4 hover:text-[#B6BBC5]"
                    >
                        <ChevronRight className="size-6 stroke-[2.75]" />
                    </button>
                ) : (
                    <button
                        type="button"
                        aria-label={localize("com_knowledge.close")}
                        onClick={() => onOpenChange(false)}
                        className="absolute right-4 top-4 z-20 inline-flex size-8 items-center justify-center rounded-md text-text-2 hover:bg-fill-1"
                    >
                        <X className="size-4" />
                    </button>
                )}
                {space && space.id === spaceId ? (
                    <>
                        <PreviewSpaceHeader
                            space={space}
                            status={status}
                            showStats={canViewFiles}
                            action={btn}
                            onAction={handleClickAction}
                        />

                        <div
                            ref={spacePreviewScrollRevealRef}
                            className="scrollbar-on-scroll flex-1 min-h-0 overflow-y-auto px-6 py-4 touch-mobile:px-0"
                            onScroll={(e) => {
                                const el = e.currentTarget;
                                if (el.scrollTop + el.clientHeight >= el.scrollHeight - 80) {
                                    void loadMoreChildren();
                                }
                            }}
                        >
                            {canViewFiles ? (
                                <div className="flex min-h-full flex-col space-y-2">
                                    <div className="mb-1 text-sm text-text-2 flex items-center gap-2 flex-wrap">
                                        <button
                                            type="button"
                                            className="text-blue-500 hover:underline"
                                            onClick={() => goToParentDepth(0)}
                                        >
                                            {localize("com_knowledge.square_preview_root_directory")}</button>
                                        {parentNameStack.map((name, idx) => {
                                            const depth = idx + 1;
                                            return (
                                                <span key={`${name}-${idx}`} className="flex items-center gap-2">
                                                    <span className="text-text-3">/</span>
                                                    <button
                                                        type="button"
                                                        onClick={() => goToParentDepth(depth)}
                                                        className={depth === parentNameStack.length ? "text-text-3 cursor-default" : "text-blue-500 hover:underline"}
                                                        disabled={depth === parentNameStack.length}
                                                    >
                                                        {name}
                                                    </button>
                                                </span>
                                            );
                                        })}
                                    </div>
                                    {filesLoadState !== "ready" || filesPreview.length === 0 ? (
                                        <PreviewFolderListState
                                            state={filesLoadState}
                                            hasParsedContent={(space.fileCount ?? 0) > 0}
                                            onRetry={() => setFilesReloadKey(key => key + 1)}
                                        />
                                    ) : (
                                        <div className="grid grid-cols-2 gap-3 min-[768px]:grid-cols-3">
                                            {filesPreview.map((f) => (
                                                <FileCard
                                                    key={f.id}
                                                    file={f}
                                                    userRole={space?.role ?? SpaceRole.MEMBER}
                                                    isSelected={false}
                                                    onSelect={() => { }}
                                                    onDownload={() => { }}
                                                    onRename={() => { }}
                                                    onDelete={() => { }}
                                                    onEditTags={() => { }}
                                                    onNavigateFolder={(folderId) => {
                                                        if (!folderId) return;
                                                        setParentStack((prev) => [...prev, folderId]);
                                                        setParentNameStack((prev) => [...prev, f.name]);
                                                    }}
                                                    onPreview={publicPreview ? undefined : handlePreviewFile}
                                                    disableClickNavigate
                                                    hideSelectionCheckbox
                                                    hideDownloadActions
                                                />
                                            ))}
                                        </div>
                                    )}

                                    {loadingChildrenMore && (
                                        <div className="py-3 text-center text-[12px] text-text-4">
                                            {localize("com_knowledge.loading")}</div>
                                    )}

                                    {!loadingChildrenMore && filesPreview.length > 0 && filesPreview.length >= childrenTotal && (
                                        <div className="py-3 text-center text-[12px] text-text-4">
                                            {localize("com_knowledge.no_more_content")}</div>
                                    )}
                                </div>
                            ) : space?.visibility === VisibilityType.APPROVAL ? (
                                <div className="flex flex-col items-center justify-center h-full min-h-[360px]">
                                    <NoPermissionIllustration className="size-[120px] mb-4" />
                                    <div className="text-[14px] font-normal text-text-3">
                                        {localize("com_knowledge.space_view_requires_approval")}
                                    </div>
                                </div>
                            ) : (
                                <div className="flex flex-col items-center justify-center h-full min-h-[360px]">
                                    <NoPermissionIllustration className="size-[120px] mb-4" />
                                    <div className="text-[14px] font-normal text-text-3">
                                        {localize("com_knowledge.space_view_requires_join")}
                                    </div>
                                </div>
                            )}
                        </div>
                    </>
                ) : (
                    <div className="flex flex-1 items-center justify-center px-6 py-4 text-sm text-text-3 touch-mobile:px-0">
                        {loadingSpace ? (
                            <LoadingIcon className="size-20 text-primary" />
                        ) : (
                            localize("com_knowledge.space_invalid_or_deleted")
                        )}
                    </div>
                )}
            </SheetContent>
        </Sheet>
    );
}
