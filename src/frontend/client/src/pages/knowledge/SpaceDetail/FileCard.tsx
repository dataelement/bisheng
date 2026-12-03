import { shouldShowFileEntryBadge } from "../fileEntryBadge";
import { Download, Edit, FileSearch, GitBranch, History, Loader2, MoreVertical, RefreshCw, Send, Share2, Shield, Tag, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { FileStatus, FileType, KnowledgeFile, SpaceRole, SpaceLevel } from "~/api/knowledge";
import { Button, Checkbox } from "~/components";
import { Card, CardContent } from "~/components/ui/Card";
import { useToastContext } from "~/Providers";
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger
} from "~/components/ui/DropdownMenu";
import { knowledgeSpaceDropdownSurfaceClassName } from "~/components/SidebarListMoreMenu";
import { cn } from "~/utils";
import FileIconRenderer from "./FileIcon";
import TagGroup from "./TagGroup";
import { useInlineRename } from "../hooks/useInlineRename";
import { formatTimeCard, getKnowledgeApprovalStatusLabel, getUploadTransientStatusLabel, isKnowledgeApprovalRejected, isKnowledgeFileLockedByPublishApproval, isKnowledgeItemPreviewable, isKnowledgeFileReparseRetryable, notifyKnowledgeFileApprovalLocked } from "../knowledgeUtils";
import { useLocalize, useMediaQuery } from "~/hooks";
import { Tooltip, TooltipContent, TooltipTrigger } from "~/components/ui/Tooltip2";
import { Badge } from "~/components/ui/Badge";

interface FileCardProps {
    file: KnowledgeFile;
    spaceLevel?: SpaceLevel;
    userRole: SpaceRole;
    isSelected: boolean;
    onSelect: (selected: boolean) => void;
    onDownload: () => void;
    onRename: (newName: string) => void;
    onDelete: () => void;
    onEditTags: () => void;
    onRetry?: () => void;
    onNavigateFolder?: (folderId?: string, folderName?: string) => void;
    onPreview?: (fileId: string) => void;
    onValidateName?: (newName: string) => string | null;
    onCancelCreate?: () => void;
    onManagePermission?: () => void;
    /** 懒查询：卡片被悬停时回调，触发按需查询该文件的操作权限 */
    onRequestPermissions?: () => void;
    canRename?: boolean;
    canDelete?: boolean;
    canDownload?: boolean;
    downloadPending?: boolean;
    canPublish?: boolean;
    onPublishFile?: (file: KnowledgeFile) => void;
    canShare?: boolean;
    onShareFile?: (file: KnowledgeFile) => void;
    disableClickNavigate?: boolean;
    hideSelectionCheckbox?: boolean;
    /** H5: render as list-row (not card tile). */
    mobileListMode?: boolean;
    /** Hide per-file download UI (icon + menu item), e.g. in read-only preview drawers. */
    hideDownloadActions?: boolean;
    versionManagementEnabled?: boolean;
    onOpenVersionManagement?: (file: KnowledgeFile) => void;
    onOpenVersionHistory?: (file: KnowledgeFile) => void;
    /** Mirrors member-management gating: creators + manage_space_relation holders. */
    canManageMembers?: boolean;
    canRetryFile?: (file: KnowledgeFile) => boolean;
    retryActionLabel?: string;
}

export function FileCard({
    file,
    spaceLevel,
    userRole,
    isSelected,
    onSelect,
    onDownload,
    onRename,
    onDelete,
    onEditTags,
    onRetry,
    onNavigateFolder,
    onPreview,
    onValidateName,
    onCancelCreate,
    onManagePermission,
    onRequestPermissions,
    canRename = false,
    canDelete = false,
    canDownload = false,
    downloadPending = false,
    canPublish = false,
    onPublishFile,
    canShare = false,
    onShareFile,
    disableClickNavigate = false,
    hideSelectionCheckbox = false,
    mobileListMode = false,
    hideDownloadActions = false,
    versionManagementEnabled = false,
    onOpenVersionManagement,
    onOpenVersionHistory,
    canManageMembers = false,
    canRetryFile,
    retryActionLabel,
}: FileCardProps) {
    const localize = useLocalize();
    const { showToast } = useToastContext();
    /** True when primary input is mouse + hover: actions reveal on card hover. Touch / coarse pointer: keep actions visible (viewport width does not matter). */
    const revealCardActionsOnHoverOnly = useMediaQuery(
        "(hover: hover) and (pointer: fine)",
    );
    const isCreating = !!file.isCreating;
    const isReadonlyDistributionEntry = (
        file.entryType === "share"
        || file.entryType === "publish"
    );
    // Active publish approval locks every action except download.
    const fileLocked = isKnowledgeFileLockedByPublishApproval(file);
    const handleHoverLock = useCallback(() => {
        notifyKnowledgeFileApprovalLocked(showToast);
    }, [showToast]);
    const [hovered, setHovered] = useState(false);
    const [moreMenuOpen, setMoreMenuOpen] = useState(false);
    // 触屏/无 hover 设备上操作按钮常驻显示、不会触发 hover，需在挂载时即请求该文件权限，
    // 否则懒查询下按钮永远拿不到权限。桌面(hover)则维持“悬停才查”。
    useEffect(() => {
        if (!revealCardActionsOnHoverOnly) onRequestPermissions?.();
    }, [revealCardActionsOnHoverOnly, onRequestPermissions]);
    const failureMessage = (
        file.status === FileStatus.FAILED ||
        file.status === FileStatus.TIMEOUT ||
        file.status === FileStatus.VIOLATION
    ) && file.errorMessage?.trim()
        ? file.errorMessage.trim()
        : null;
    const approvalStatusLabel = getKnowledgeApprovalStatusLabel(file);
    const approvalReason = file.approvalReason?.trim() || null;

    const isAdmin = userRole === SpaceRole.CREATOR || userRole === SpaceRole.ADMIN;
    const isFolder = file.type === FileType.FOLDER;

    const {
        isRenaming,
        renameValue,
        setRenameValue,
        inputRef,
        ext,
        handleRenameSubmit,
        handleKeyDown,
        startRenaming,
    } = useInlineRename({
        fileName: file.name,
        isFolder,
        isCreating,
        onRename,
        onValidateName,
        onCancelCreate,
    });

    // formatTime is now imported from ../knowledgeUtils

    const nameToneClass = isKnowledgeItemPreviewable(file)
        ? "text-[#212121]"
        : "text-[#999]";

    const renderStatusBadge = () => {
        if (isFolder) return null;

        const approvalLabel = approvalStatusLabel;
        const statusReason = failureMessage || approvalReason;

        let badge: React.ReactNode = null;
        if (approvalLabel) {
            const rejected = isKnowledgeApprovalRejected(file);
            badge = (
                <span
                    className={cn(
                        "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-sm px-2 py-0.5 text-xs font-medium",
                        rejected ? "bg-[#fff2f0] text-[#f53f3f]" : "bg-[#e8f3ff] text-[#165dff]",
                    )}
                >
                    <span className={cn("size-1.5 shrink-0 rounded-full", rejected ? "bg-[#f53f3f]" : "bg-[#165dff]")} />
                    {approvalLabel}
                </span>
            );
        } else {
            const config: Record<string, { label: string; color: string; bg: string; dot: string }> = {
                [FileStatus.UPLOADING]: { label: localize("com_knowledge.uploading_status"), color: "text-[#165dff]", bg: "bg-[#e8f3ff]", dot: "bg-[#165dff]" },
                [FileStatus.PROCESSING]: { label: localize("com_knowledge.parsing_status"), color: "text-[#165dff]", bg: "bg-[#e8f3ff]", dot: "bg-[#165dff]" },
                [FileStatus.WAITING]: { label: localize("com_knowledge.queueing_status"), color: "text-[#165dff]", bg: "bg-[#e8f3ff]", dot: "bg-[#165dff]" },
                [FileStatus.REBUILDING]: { label: localize("com_knowledge.rebuilding_status"), color: "text-[#165dff]", bg: "bg-[#e8f3ff]", dot: "bg-[#165dff]" },
                [FileStatus.FAILED]: { label: localize("com_knowledge.fail"), color: "text-[#f53f3f]", bg: "bg-[#fff2f0]", dot: "bg-[#f53f3f]" },
                [FileStatus.TIMEOUT]: { label: localize("com_knowledge.timeout"), color: "text-[#f53f3f]", bg: "bg-[#fff2f0]", dot: "bg-[#f53f3f]" },
                [FileStatus.VIOLATION]: { label: localize("com_knowledge.violation"), color: "text-[#f53f3f]", bg: "bg-[#fff2f0]", dot: "bg-[#f53f3f]" },
            };
            if (file.status === FileStatus.UPLOADING) {
                const label = getUploadTransientStatusLabel(file, localize);
                badge = (
                    <span
                        className={cn(
                            "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-sm px-2 py-0.5 text-xs font-medium",
                            "bg-[#e8f3ff] text-[#165dff]",
                        )}
                    >
                        <span className="size-1.5 shrink-0 rounded-full bg-[#165dff]" />
                        {label}
                    </span>
                );
            } else {
            const item = file.status !== undefined ? config[file.status] : undefined;
            if (!item) return null;
            badge = (
                <span
                    className={cn(
                        "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-sm px-2 py-0.5 text-xs font-medium",
                        item.bg,
                        item.color,
                    )}
                >
                    <span className={cn("size-1.5 shrink-0 rounded-full", item.dot)} />
                    {item.label}
                </span>
            );
            }
        }

        if (!badge) return null;
        if (!statusReason) return badge;

        return (
            <Tooltip>
                <TooltipTrigger asChild>
                    <span className="inline-flex">
                        {badge}
                    </span>
                </TooltipTrigger>
                <TooltipContent noArrow side="top" className="max-w-[320px] rounded-md bg-[#1D2129] px-3 py-2 text-left text-xs leading-5 text-white">
                    {statusReason}
                </TooltipContent>
            </Tooltip>
        );
    };

    const getStatusText = () => {
        if (isRenaming) {
            return (
                <div className="flex-1 min-w-0 pr-1">
                    <div className="flex items-center gap-1 min-w-0">
                        <input
                            ref={inputRef}
                            type="text"
                            value={renameValue}
                            onChange={(e) => setRenameValue(e.target.value)}
                            onBlur={handleRenameSubmit}
                            onKeyDown={handleKeyDown}
                            onClick={(e) => e.stopPropagation()}
                            className="flex-1 min-w-0 h-6 px-1.5 text-sm border border-[#165dff] rounded outline-none shadow-[0_0_0_2px_rgba(22,93,255,0.2)] bg-white font-normal"
                        />
                        {ext && (
                            <span
                                data-testid="rename-ext-suffix"
                                className="shrink-0 text-sm text-[#86909c] select-none"
                            >
                                {ext}
                            </span>
                        )}
                    </div>
                </div>
            );
        }

        const versionBadge = versionManagementEnabled && file.is_multi_version && file.version_no != null && file.version_no >= 1 && (
            <span className="flex h-5 shrink-0 items-center justify-center rounded bg-[#E8F3FF] px-1.5 text-xs font-medium text-[#165DFF]">
                {`V${file.version_no}`}
            </span>
        );
        const entryBadge = !isFolder && shouldShowFileEntryBadge(file.entryType, spaceLevel, file.entryStatus) && (
            <span className="flex h-5 shrink-0 items-center rounded bg-[#f2f3f5] px-1.5 text-xs text-[#4e5969]">
                {file.entryStatus === "invalid"
                    ? file.distributionInvalidReason === "manager_file_deleted"
                        ? "已失效：原文件已删除"
                        : file.distributionInvalidReason === "superseded_by_newer_publish"
                            ? "已失效：已被新的发布替代"
                            : "已失效：原管理知识库已删除"
                    : file.entryType === "manager"
                    ? "管理文件"
                    : file.entryType === "publish"
                        ? "发布文件"
                        : "分享文件"}
            </span>
        );
        const similarIndicator = versionManagementEnabled && !isReadonlyDistributionEntry && canManageMembers && file.has_similar && (
            <button
                type="button"
                onClick={(e) => {
                    e.stopPropagation();
                    onOpenVersionManagement?.(file);
                }}
                className="flex h-5 shrink-0 items-center gap-1 rounded bg-[#FFF3E8] px-1.5 text-xs text-[#F76F44] hover:bg-[#FFE6D2]"
            >
                <FileSearch className="size-3" />
                {localize("com_knowledge.version.pill_similar")}
            </button>
        );

        if (isFolder) {
            return (
                <div className="flex min-w-0 items-center gap-2">
                    {versionBadge}
                    {similarIndicator}
                    {entryBadge}
                    <span className={cn("truncate", nameToneClass)}>{file.name}</span>
                </div>
            );
        }
        return (
            <div className="flex min-w-0 items-center gap-2">
                {versionBadge}
                {similarIndicator}
                {entryBadge}
                <span className={cn("min-w-0 flex-1 truncate", nameToneClass)}>{file.name}</span>
                {renderStatusBadge()}
            </div>
        );
    };

    const handleCardClick = () => {
        if (isCreating || isRenaming) return;
        // Folder click is treated as "enter folder"/"navigate directory"
        // (depending on the parent component's onNavigateFolder implementation).
        if (isFolder) {
            onNavigateFolder?.(file.id, file.name);
            return;
        }

        if (!isKnowledgeItemPreviewable(file)) return;

        // Space square drawer sets disableClickNavigate to avoid relying on default navigation;
        // still honor explicit onPreview when provided.
        if (disableClickNavigate && !onPreview) return;
        onPreview?.(file.id);
    };

    const defaultCanRetry = isKnowledgeFileReparseRetryable(file);
    const hasRetryOption = Boolean(onRetry && (canRetryFile ? canRetryFile(file) : defaultCanRetry));
    const retryText = retryActionLabel ?? localize("com_knowledge.retry");
    const canEditTags = isAdmin && !isFolder && !isReadonlyDistributionEntry;
    const canRenameContent = canRename && !isReadonlyDistributionEntry;
    const canRetry = isAdmin && hasRetryOption && file.entryStatus !== "invalid";
    const showPublish = (
        file.status === FileStatus.SUCCESS
        && canPublish
        && Boolean(onPublishFile)
        && !isFolder
        && !isReadonlyDistributionEntry
    );
    const showShare = canShare && Boolean(onShareFile) && !isFolder && file.entryType !== "share";
    const showMoreMenu = showPublish || showShare || canEditTags || canRenameContent || canRetry || canDelete || Boolean(onManagePermission);
    /** 有「更多」时下载只在菜单内；无更多（普通成员/预览）时单独显示下载图标 */
    const showInlineDownloadButton = canDownload && !hideDownloadActions && !showMoreMenu;
    const showMenuDownloadItem = canDownload && !hideDownloadActions;
    const showCardActions = moreMenuOpen || hovered;
    const cardOpensPreviewOrFolder =
        !isCreating &&
        !isRenaming &&
        (isFolder || isKnowledgeItemPreviewable(file));

    return (
        <Card
            className={cn(
                "group rounded-md overflow-hidden border-[0.5px] p-0 gap-0 py-0 shadow-none max-[767px]:rounded-[6px]",
                cardOpensPreviewOrFolder ? "cursor-pointer" : "cursor-default",
                isSelected
                    ? "border-primary shadow-sm"
                    : "border-[#ECECEC] hover:border-[#c9cdd4]",
                hovered && "shadow-md",
                file.entryStatus === "invalid" && "opacity-60 grayscale",
            )}
            style={{
                transitionProperty: 'background-color',
                transitionDuration: '350ms',
                transitionTimingFunction: 'ease-in-out'
            }}
            onMouseEnter={() => { setHovered(true); onRequestPermissions?.(); }}
            onMouseLeave={() => setHovered(false)}
            onClick={handleCardClick}
        >
            <CardContent className={cn(
                "flex flex-col p-0",
                mobileListMode && "max-[767px]:flex-row max-[767px]:items-center max-[767px]:gap-2 max-[767px]:p-1"
            )}>
                {!hideSelectionCheckbox && mobileListMode && (
                    <div className="hidden max-[767px]:flex max-[767px]:shrink-0 max-[767px]:items-center max-[767px]:justify-center max-[767px]:pl-1 max-[767px]:pr-0.5">
                        <Checkbox
                            className={isSelected ? "border-primary" : "border-gray-400"}
                            checked={isSelected}
                            onCheckedChange={(checked) => onSelect(!!checked)}
                            onPointerDown={(e) => e.stopPropagation()}
                            onMouseDown={(e) => e.stopPropagation()}
                            onClick={(e) => e.stopPropagation()}
                        />
                    </div>
                )}
                {/* 缩略图或图标区域 */}
                <div className={cn(
                    "relative flex h-[106px] shrink-0 items-center justify-center",
                    mobileListMode && "max-[767px]:h-12 max-[767px]:w-12 max-[767px]:rounded-[4px]",
                    isFolder ? "bg-[#FAFCFF]" : "bg-gray-50"
                )}>
                    <FileIconRenderer file={file} isFolder={isFolder} />

                    {!hideSelectionCheckbox && (
                        <div
                            className={cn(
                                "absolute left-2 top-2 z-10 transition-opacity",
                                mobileListMode && "max-[767px]:hidden",
                                !revealCardActionsOnHoverOnly
                                    ? "opacity-100"
                                    : isSelected
                                    ? "opacity-100"
                                    : "opacity-0 group-hover:opacity-100"
                            )}
                        >
                            <Checkbox
                                className={isSelected ? "border-primary" : "border-gray-400"}
                                checked={isSelected}
                                onCheckedChange={(checked) => onSelect(!!checked)}
                                onPointerDown={(e) => e.stopPropagation()}
                                onMouseDown={(e) => e.stopPropagation()}
                                onClick={(e) => e.stopPropagation()}
                            />
                        </div>
                    )}

                    {!mobileListMode && (
                        <div
                            className={cn(
                                "absolute right-2 top-2 z-20 flex items-center gap-1 transition-opacity",
                                !revealCardActionsOnHoverOnly
                                    ? "pointer-events-auto opacity-100"
                                    : showCardActions
                                    ? "pointer-events-auto opacity-100"
                                    : "pointer-events-none opacity-0 group-hover:pointer-events-auto group-hover:opacity-100"
                            )}
                        >
                            {showInlineDownloadButton && (
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="w-5 h-5 rounded-md hover:bg-gray-100 shrink-0"
                                    onClick={(e) => { e.stopPropagation(); onDownload(); }}
                                    title={localize("com_knowledge.download")}
                                    disabled={downloadPending}
                                    aria-busy={downloadPending}
                                >
                                    {downloadPending
                                        ? <Loader2 className="size-3.5 animate-spin text-[#4e5969]" />
                                        : <Download className="size-3.5 text-[#4e5969] group-hover:text-[#1d2129]" />}
                                </Button>
                            )}
                            {showMoreMenu && (
                                fileLocked ? (
                                    <span
                                        className="inline-flex size-5 cursor-not-allowed items-center justify-center rounded-md opacity-50"
                                        onMouseEnter={handleHoverLock}
                                    >
                                        <MoreVertical className="size-4 text-[#4e5969]" />
                                    </span>
                                ) : (
                                <DropdownMenu open={moreMenuOpen} onOpenChange={setMoreMenuOpen}>
                                    <DropdownMenuTrigger asChild>
                                        <Button
                                            variant="outline"
                                            size="icon"
                                            className="w-5 h-5 rounded-md shrink-0"
                                            onClick={(e) => e.stopPropagation()}
                                        >
                                            <MoreVertical className="size-4 text-[#4e5969] group-hover:text-[#1d2129]" />
                                        </Button>
                                    </DropdownMenuTrigger>

                                    <DropdownMenuContent
                                        align="end"
                                        className={cn("min-w-[120px]", knowledgeSpaceDropdownSurfaceClassName)}
                                        onClick={(e) => e.stopPropagation()}
                                    >
                                        {showMenuDownloadItem && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onDownload(); }}
                                                className="flex items-center"
                                                disabled={downloadPending}
                                            >
                                                {downloadPending
                                                    ? <Loader2 className="mr-2 size-4 shrink-0 animate-spin" />
                                                    : <Download className="mr-2 size-4 shrink-0" />}
                                                {localize("com_knowledge.download")}
                                            </DropdownMenuItem>
                                        )}

                                        {showPublish && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onPublishFile?.(file); }}
                                                className="flex items-center"
                                            >
                                                <Send className="mr-2 size-4 shrink-0" />
                                                发布
                                            </DropdownMenuItem>
                                        )}
                                        {showShare && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onShareFile?.(file); }}
                                                className="flex items-center"
                                            >
                                                <Share2 className="mr-2 size-4 shrink-0" />
                                                分享
                                            </DropdownMenuItem>
                                        )}

                                        {onManagePermission && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onManagePermission(); }}
                                                className="flex items-center"
                                            >
                                                <Shield className="mr-2 size-4 shrink-0" />
                                                {localize("com_permission.manage_permission")}
                                            </DropdownMenuItem>
                                        )}

                                        {canEditTags && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onEditTags(); }}
                                                className="flex items-center"
                                            >
                                                <Tag className="mr-2 size-4 shrink-0" />
                                                {localize("com_knowledge.edit_tags")}
                                            </DropdownMenuItem>
                                        )}
                                        {canRenameContent && (
                                            <DropdownMenuItem
                                                onClick={(e) => {
                                                    e.stopPropagation();
                                                    startRenaming();
                                                }}
                                                className="flex items-center"
                                            >
                                                <Edit className="mr-2 size-4 shrink-0" />
                                                {localize("com_knowledge.rename")}
                                            </DropdownMenuItem>
                                        )}
                                        {canRetry && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onRetry?.(); }}
                                                className="flex items-center"
                                            >
                                                <RefreshCw className="mr-2 size-4 shrink-0" />
                                                {retryText}
                                            </DropdownMenuItem>
                                        )}
                                        {versionManagementEnabled && !isFolder && !isReadonlyDistributionEntry && file.status === FileStatus.SUCCESS && isAdmin && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onOpenVersionManagement?.(file); }}
                                                className="flex items-center"
                                            >
                                                <GitBranch className="mr-2 size-4 shrink-0" />
                                                {localize("com_knowledge.version.menu_version_management")}
                                            </DropdownMenuItem>
                                        )}
                                        {versionManagementEnabled && !isFolder && file.is_multi_version && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onOpenVersionHistory?.(file); }}
                                                className="flex items-center"
                                            >
                                                <History className="mr-2 size-4 shrink-0" />
                                                {localize("com_knowledge.version.menu_version_history")}
                                            </DropdownMenuItem>
                                        )}
                                        {canDelete && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onDelete(); }}
                                                className="flex items-center text-[#f53f3f] focus:text-[#f53f3f]"
                                            >
                                                <Trash2 className="mr-2 size-4 shrink-0" />
                                                {localize("com_knowledge.delete")}
                                            </DropdownMenuItem>
                                        )}
                                    </DropdownMenuContent>
                                </DropdownMenu>
                                )
                            )}
                        </div>
                    )}
                </div>

                {/* 底部内容区域 */}
                <div className={cn(
                    "p-1",
                    mobileListMode && "max-[767px]:min-w-0 max-[767px]:flex-1 max-[767px]:pr-1"
                )}>
                    {/* 文件名和状态 */}
                    <div className="flex items-center text-sm font-medium min-w-0">
                        {getStatusText()}
                    </div>

                    {/* 底部信息 (标签、数量和时间) */}
                    <div className="flex items-center justify-between mt-1 min-w-0 gap-2">
                        <div className="flex items-center flex-1 min-w-0 min-h-[24px]">
                            {isFolder && file.folderStatsLoading && (
                                <Loader2
                                    size={14}
                                    className="animate-spin text-[#86909c]"
                                    role="status"
                                    aria-label={`${file.name} 文件夹数量加载中`}
                                />
                            )}
                            {isFolder && file.folderStatsError && (
                                <span className="text-xs text-[#86909c] whitespace-nowrap">--</span>
                            )}
                            {isAdmin && isFolder && !file.folderStatsLoading && !file.folderStatsError && file.fileNum != null && (
                                <span className="text-xs text-[#86909c] whitespace-nowrap">
                                    {localize("com_knowledge_items_count", { count: file.fileNum ?? 0 })}
                                </span>
                            )}
                            {!isAdmin && isFolder && !file.folderStatsLoading && !file.folderStatsError && file.fileNum != null && (
                                <span className="text-xs text-[#86909c] whitespace-nowrap">
                                    {localize("com_knowledge_items_count", { count: file.successFileNum ?? 0 })}
                                </span>
                            )}
                            {(!isFolder && file.tags && file.tags.length > 0) && (
                                <TagGroup tags={file.tags} />
                            )}
                        </div>
                        <span className="text-[#999] text-xs shrink-0 ">{formatTimeCard(file.updatedAt)}</span>
                    </div>
                </div>

                {mobileListMode && (
                    <div
                        className={cn(
                            "flex shrink-0 items-center gap-1 pr-1 transition-opacity",
                            !revealCardActionsOnHoverOnly
                                ? "pointer-events-auto opacity-100"
                                : showCardActions
                                  ? "pointer-events-auto opacity-100"
                                  : "pointer-events-none opacity-0 group-hover:pointer-events-auto group-hover:opacity-100",
                        )}
                    >
                    {showMenuDownloadItem && (
                        <Button
                            variant="outline"
                            size="icon"
                            className="h-5 w-5 shrink-0 rounded-md hover:bg-gray-100"
                            onClick={(e) => { e.stopPropagation(); onDownload(); }}
                            title={localize("com_knowledge.download")}
                            disabled={downloadPending}
                            aria-busy={downloadPending}
                        >
                            {downloadPending
                                ? <Loader2 className="size-3.5 animate-spin text-[#4e5969]" />
                                : <Download className="size-3.5 text-[#4e5969]" />}
                        </Button>
                    )}
                    {showMoreMenu && (
                        fileLocked ? (
                            <span
                                className="inline-flex size-5 cursor-not-allowed items-center justify-center rounded-md opacity-50"
                                onMouseEnter={handleHoverLock}
                            >
                                <MoreVertical className="size-4 text-[#4e5969]" />
                            </span>
                        ) : (
                        <DropdownMenu open={moreMenuOpen} onOpenChange={setMoreMenuOpen}>
                            <DropdownMenuTrigger asChild>
                                <Button
                                    variant="outline"
                                    size="icon"
                                    className="h-5 w-5 shrink-0 rounded-md"
                                    onClick={(e) => e.stopPropagation()}
                                >
                                    <MoreVertical className="size-4 text-[#4e5969]" />
                                </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent
                                align="end"
                                className={cn("min-w-[120px]", knowledgeSpaceDropdownSurfaceClassName)}
                                onClick={(e) => e.stopPropagation()}
                            >
                                        {showMenuDownloadItem && (
                                            <DropdownMenuItem
                                                onClick={(e) => { e.stopPropagation(); onDownload(); }}
                                                className="flex items-center"
                                                disabled={downloadPending}
                                            >
                                        {downloadPending
                                            ? <Loader2 className="mr-2 size-4 shrink-0 animate-spin" />
                                            : <Download className="mr-2 size-4 shrink-0" />}
                                                {localize("com_knowledge.download")}
                                            </DropdownMenuItem>
                                        )}

                                {showPublish && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onPublishFile?.(file); }}
                                        className="flex items-center"
                                    >
                                        <Send className="mr-2 size-4 shrink-0" />
                                        发布
                                    </DropdownMenuItem>
                                )}
                                {showShare && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onShareFile?.(file); }}
                                        className="flex items-center"
                                    >
                                        <Share2 className="mr-2 size-4 shrink-0" />
                                        分享
                                    </DropdownMenuItem>
                                )}

                                {onManagePermission && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onManagePermission(); }}
                                        className="flex items-center"
                                    >
                                        <Shield className="mr-2 size-4 shrink-0" />
                                        {localize("com_permission.manage_permission")}
                                    </DropdownMenuItem>
                                )}

                                {canEditTags && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onEditTags(); }}
                                        className="flex items-center"
                                    >
                                        <Tag className="mr-2 size-4 shrink-0" />
                                        {localize("com_knowledge.edit_tags")}
                                    </DropdownMenuItem>
                                )}
                                {canRenameContent && (
                                    <DropdownMenuItem
                                        onClick={(e) => {
                                            e.stopPropagation();
                                            startRenaming();
                                        }}
                                        className="flex items-center"
                                    >
                                        <Edit className="mr-2 size-4 shrink-0" />
                                        {localize("com_knowledge.rename")}
                                    </DropdownMenuItem>
                                )}
                                {canRetry && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onRetry?.(); }}
                                        className="flex items-center"
                                    >
                                        <RefreshCw className="mr-2 size-4 shrink-0" />
                                        {retryText}
                                    </DropdownMenuItem>
                                )}
                                {versionManagementEnabled && !isFolder && !isReadonlyDistributionEntry && file.status === FileStatus.SUCCESS && isAdmin && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onOpenVersionManagement?.(file); }}
                                        className="flex items-center"
                                    >
                                        <GitBranch className="mr-2 size-4 shrink-0" />
                                        {localize("com_knowledge.version.menu_version_management")}
                                    </DropdownMenuItem>
                                )}
                                {versionManagementEnabled && !isFolder && file.is_multi_version && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onOpenVersionHistory?.(file); }}
                                        className="flex items-center"
                                    >
                                        <History className="mr-2 size-4 shrink-0" />
                                        {localize("com_knowledge.version.menu_version_history")}
                                    </DropdownMenuItem>
                                )}
                                {canDelete && (
                                    <DropdownMenuItem
                                        onClick={(e) => { e.stopPropagation(); onDelete(); }}
                                        className="flex items-center text-[#f53f3f] focus:text-[#f53f3f]"
                                    >
                                        <Trash2 className="mr-2 size-4 shrink-0" />
                                        {localize("com_knowledge.delete")}
                                    </DropdownMenuItem>
                                )}
                            </DropdownMenuContent>
                        </DropdownMenu>
                        )
                    )}
                    </div>
                )}
            </CardContent>
        </Card>
    );
}
