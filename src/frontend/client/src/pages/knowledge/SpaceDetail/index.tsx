import type { KnowledgeSpaceContentProps } from "./knowledgeSpaceTypes";
import { getKnowledgeBatchActions } from "./getKnowledgeBatchActions";
import { useKnowledgeSelectionActions } from "./useKnowledgeSelectionActions";
import { useKnowledgeSpaceHeader } from "./useKnowledgeSpaceHeader";
import { useEffect, useRef, useState } from "react";
import { useRecoilValue, useRecoilState } from "recoil";
import { knowledgeSelectedFilesState } from "../selectionStore";
import { FileStatus, FileType, SortDirection, SortType } from "~/api/knowledge";
import { useConfirm, useToastContext } from "~/Providers";
import { useKnowledgeMoveDrag } from "../hooks/useKnowledgeMoveDrag";
import {
  getAllowedExtensions,
  getFileInputAccept,
  isKnowledgeItemRetryable,
  isKnowledgeItemUploading,
  resolveUploadSizeLimits,
} from "../knowledgeUtils";
import { bishengConfState } from "~/pages/appChat/store/atoms";
import { LoadMore } from "./LoadMore";
import { useLocalize, usePrefersMobileLayout, useScrollRevealRef } from "~/hooks";
import { useRefreshEffectiveQuota } from "~/hooks/useEffectiveQuota";
import { useStorageQuotaGuard } from "~/hooks/usePersonalStorageQuota";
import { useKnowledgeFilePermissions } from "./useKnowledgeFilePermissions";
import { useKnowledgeUploads } from "./useKnowledgeUploads";
import { useProviderFileUploads } from "../hooks/useProviderFileUploads";
import { useUploadRequest } from "../hooks/useUploadRequest";
import { useKnowledgeFileActions } from "./useKnowledgeFileActions";
import { useKnowledgeCardColumns } from "./useKnowledgeCardColumns";
import { KnowledgeSpacePresentation } from "./KnowledgeSpacePresentation";

interface KnowledgeSpacePorts {
  localize: ReturnType<typeof useLocalize>;
  showToast: ReturnType<typeof useToastContext>["showToast"];
  confirm: ReturnType<typeof useConfirm>;
}

function useKnowledgeSpaceDetail(
  {
    space,
    files,
    downloadPages,
    downloadEpoch,
    onLoadMore,
    hasMore,
    loading,
    loadError = false,
    loadMoreError = false,
    onSearch,
    onFilterStatus,
    onSort,
    onNavigateFolder,
    onUploadFile,
    onUploadFolder,
    onCreateFolder,
    onRenameFile,
    onDeleteFile,
    onBatchDeleteFiles,
    onEditTags,
    currentPath,
    currentFolderId,
    onDragStateChange,
    uploadingFiles = [],
    creatingFolder,
    uploadingFolder = null,
    onCancelCreateFolder,
    onGoKnowledgeSquare,
    onOpenSystemMenu,
    onToggleSpaceList,
    spaceListOpen = false,
    onEditSpace,
    onDeleteSpace,
    onLeaveSpace,
    onOpenSearch,
    searchMode = false,
    onCloseSearch,
    onSelectionActiveChange,
  }: KnowledgeSpaceContentProps,
  { localize, showToast, confirm }: KnowledgeSpacePorts,
) {
  const isH5 = usePrefersMobileLayout();
  const fileListScrollRevealRef = useScrollRevealRef<HTMLDivElement>();
  const displayFiles = [
    ...(creatingFolder ? [creatingFolder] : []),
    // In-progress folder upload: show its placeholder card (keyed to the space +
    // folder it was started in, like the file placeholders below) so it stays put
    // when the user navigates elsewhere mid-upload.
    ...(uploadingFolder &&
    String(uploadingFolder.spaceId) === String(space.id) &&
    String(uploadingFolder.parentId ?? "") === String(currentFolderId ?? "")
      ? [uploadingFolder]
      : []),
    // Uploading placeholders are keyed to the space AND folder they were
    // started in (placeholder.parentId = the folder at upload time). Filter to
    // the active space + current folder so an in-progress root upload does not
    // leak into a subfolder's list (and vice versa), and uploads in space A
    // don't show in space B after switching.
    ...uploadingFiles.filter(
      (f) =>
        String(f.spaceId) === String(space.id) &&
        String(f.parentId ?? "") === String(currentFolderId ?? ""),
    ),
    ...files,
  ];

  // Infinite scroll: trigger the next page when the scroll container nears its bottom.
  const handleListScroll = (e: React.UIEvent<HTMLDivElement>) => {
    if (!hasMore || loading) return;
    const el = e.currentTarget;
    if (el.scrollHeight - el.scrollTop - el.clientHeight <= 240) {
      onLoadMore();
    }
  };

  const [searchQuery, setSearchQuery] = useState("");
  const [searchTagIds, setSearchTagIds] = useState<number[]>([]);
  const [viewMode, setViewModeState] = useState<"card" | "list">(() => {
    if (typeof window === "undefined") return "list";
    return localStorage.getItem("knowledge-view-mode") === "card" ? "card" : "list";
  });
  const setViewMode = (mode: "card" | "list") => {
    setViewModeState(mode);
    localStorage.setItem("knowledge-view-mode", mode);
  };
  // Wiki 知识图谱 is an in-space surface, so it must not survive a space switch.
  const [wikiOpen, setWikiOpen] = useState(false);

  // Shared atom (not local state) so the bottom AI dock can clear the selection
  // on focus/send without prop drilling. See selectionStore.ts.
  const [selectedFiles, setSelectedFiles] = useRecoilState(knowledgeSelectedFilesState);
  const [statusFilter, setStatusFilter] = useState<FileStatus[]>([]);
  const [sortBy, setSortBy] = useState<SortType | undefined>(undefined);
  const [sortDirection, setSortDirection] = useState<SortDirection | undefined>(undefined);
  const [editingTagsFileId, setEditingTagsFileId] = useState<string | null>(null);
  const [isBatchTagging, setIsBatchTagging] = useState(false);
  const [contextMenuOpen, setContextMenuOpen] = useState(false);
  const [contextMenuPosition, setContextMenuPosition] = useState({
    x: 0,
    y: 0,
  });

  // Card view: compute columns by *container width* (not viewport width).
  // Thresholds (container width):
  // >=1296: 7, 1024-1295: 6, 768-1023: 5, 600-767: 4, 480-599: 3, 320-479: 2, <320: 1
  const cardColumns = useKnowledgeCardColumns({ displayFiles, viewMode });

  useEffect(() => {
    setSelectedFiles(new Set());
    setSearchQuery("");
    setSearchTagIds([]);
    setWikiOpen(false);
  }, [setSelectedFiles, space.id]);

  const {
    isAdmin,
    ensureSpaceActions,
    canShareSpace,
    canDeleteSpace,
    canManageMembers,
    canEditSpace,
    canReadSpaceTags,
    canReadSpace,
    canLeaveSpace,
    versionManagementEnabled: nativeVersionsEnabled,
    queryClient,
    spaceIdNum,
    versionMgmtFile,
    setVersionMgmtFile,
    versionHistoryFile,
    setVersionHistoryFile,
    similarDialogOpen,
    setSimilarDialogOpen,
    similarRestrictIds,
    setSimilarRestrictIds,
    handleProcessSimilar,
    handleVersionAction,
    showShareInMenu,
    handleCopyShareLink,
  } = useKnowledgeSpaceHeader({
    selectedFiles,
    space,
    currentFolderId,
    onDeleteFile,
    localize,
    showToast,
  });

  const isSearching = searchQuery.trim().length > 0 || searchTagIds.length > 0;
  const [permTarget, setPermTarget] = useState<{
    id: string;
    name: string;
    type: "folder" | "knowledge_file";
  } | null>(null);
  const listBottomStatus =
    displayFiles.length > 0 ? (
      <>
        {hasMore && !loadMoreError ? (
          <LoadMore
            onLoad={onLoadMore}
            loading={loading}
            disabled={loading}
            loadingText={localize("com_list_loading_more")}
          />
        ) : null}
        {!hasMore ? (
          <div className="col-span-full flex h-10 w-full items-center justify-center text-xs text-text-4">
            {loadMoreError ? localize("com_list_load_failed") : localize("com_list_all_loaded")}
          </div>
        ) : null}
      </>
    ) : null;

  const isStorageBlocked = useStorageQuotaGuard();
  const refreshQuota = useRefreshEffectiveQuota();

  const filePermissions = useKnowledgeFilePermissions({
    displayFiles,
    space,
    currentFolderId,
    downloadPages,
    downloadEpoch,
  });
  const {
    canCreateFolder: hasCreateFolderAction,
    canUploadFile: hasUploadAction,
    canMoveFile,
    ensureFilePermissions,
    permissionEntryIds,
    moveEntryIds,
    deleteEntryIds,
    renameEntryIds,
    downloadEntryIds,
  } = filePermissions;

  const providerUploads = useProviderFileUploads(space.id, currentFolderId, hasUploadAction, onUploadFile, () => onDeleteFile(""));
  const { canUploadFile, canUploadNativeExtras, canUploadFolder } = providerUploads;
  const canCreateFolder = providerUploads.isNative && hasCreateFolderAction;
  const versionManagementEnabled = providerUploads.isNative && nativeVersionsEnabled;

  // Blank-area right-click menu opens when the user can upload a file OR create a folder.
  const canUseContextMenuActions = (canUploadFile || canCreateFolder) && !isSearching;
  // Read max file size from env config (MB), fallback to default 200MB
  const bishengConfig = useRecoilValue(bishengConfState);
  const uploadSizeLimits = resolveUploadSizeLimits(bishengConfig);
  const maxFileSizeMB = uploadSizeLimits.defaultMaxMB;
  const enableEtl4lm = bishengConfig?.enable_etl4lm ?? false;
  const allowedExtensions = getAllowedExtensions(enableEtl4lm);
  const fileInputAccept = getFileInputAccept(enableEtl4lm);

  // ─── File Upload Trigger ─────────────────────────────────────────────
  const uploadActions = useKnowledgeUploads({
    localize,
    setContextMenuOpen,
    setContextMenuPosition,
    queryClient,
    canUploadFile,
    canUploadNativeExtras,
    canUploadFolder,
    canUseContextMenuActions,
    showToast,
    confirm,
    isStorageBlocked,
    refreshQuota,
    uploadSizeLimits,
    maxFileSizeMB,
    enableEtl4lm,
    allowedExtensions,
    space,
    onUploadFile: providerUploads.uploadFiles,
    onUploadFolder: providerUploads.isNative ? onUploadFolder : providerUploads.uploadFolder,
    onDeleteFile,
    currentFolderId,
    onDragStateChange,
  });

  // ─── Viewer upload application (F027) ────────────────────────────────
  // The entrance only exists when the server says this caller may apply; files
  // never enter the list before an approver decides, so nothing is refreshed here.
  const applyActions = useUploadRequest({
    spaceId: space.id,
    currentFolderId,
    canApplyUpload: providerUploads.canApplyUpload,
    localize,
    showToast,
    limits: uploadSizeLimits,
    allowedExtensions,
  });

  const {
    handleSearch,
    handleStatusFilter,
    handleSort,
    isFolderUploadPlaceholder,
    handleSelectFile,
    handleManagePermission,
    handleSelectAll,
  } = useKnowledgeSelectionActions({
    displayFiles,
    setSearchQuery,
    setSearchTagIds,
    selectedFiles,
    setSelectedFiles,
    statusFilter,
    setStatusFilter,
    sortBy,
    setSortBy,
    sortDirection,
    setSortDirection,
    setPermTarget,
    onSearch,
    onFilterStatus,
    onSort,
  });

  const selectableFiles = displayFiles.filter((f) => !isFolderUploadPlaceholder(f));
  const isAllSelectedOnPage =
    selectableFiles.length > 0 && selectableFiles.every((f) => selectedFiles.has(f.id));
  const isSelectionIndeterminate =
    !isAllSelectedOnPage && selectableFiles.some((f) => selectedFiles.has(f.id));
  const hasFailedFiles = displayFiles.some(
    (f) => selectedFiles.has(f.id) && isKnowledgeItemRetryable(f),
  );
  const hasFoldersSelected = displayFiles.some(
    (f) => selectedFiles.has(f.id) && f.type === FileType.FOLDER,
  );
  const selectedList = displayFiles.filter((f) => selectedFiles.has(f.id));
  const selectedPermissionKey = selectedList.map((file) => file.id).sort().join("|");
  const listedFiles = useRef(displayFiles);
  listedFiles.current = displayFiles;
  useEffect(() => {
    const wanted = new Set(selectedPermissionKey.split("|").filter(Boolean));
    for (const file of listedFiles.current) {
      if (wanted.has(file.id)) void ensureFilePermissions(file);
    }
  }, [ensureFilePermissions, selectedPermissionKey]);
  // Each batch entry follows the effective action the server will enforce.
  // A selection with none of that action does not offer the entry.
  const actionableSelection = selectedList.filter(
    (file) => !isKnowledgeItemUploading(file) && /^[1-9][0-9]*$/.test(file.id),
  );
  const canBatchMove = actionableSelection.some((file) => moveEntryIds.has(file.id));
  const canBatchDelete = actionableSelection.some((file) => deleteEntryIds.has(file.id));
  // A provider space has no local archive to build: its batch download port is
  // refused by design (`provider_batch_unsupported`, capabilities say
  // `batch_download: unsupported`). Offering the entry only produced a failed
  // toast, so it stays native-only like tagging.
  const canBatchDownload =
    providerUploads.isNative && actionableSelection.some((file) => downloadEntryIds.has(file.id));
  const canBatchTag =
    providerUploads.isNative &&
    actionableSelection.length > 0 &&
    actionableSelection.every((file) => file.type !== FileType.FOLDER) &&
    actionableSelection.some(
      (file) =>
        renameEntryIds.has(file.id) &&
        file.status !== FileStatus.PROCESSING &&
        file.status !== FileStatus.REBUILDING,
    );
  const canBatchRetry = actionableSelection.some(
    (file) => renameEntryIds.has(file.id) && isKnowledgeItemRetryable(file),
  );

  const fileActions = useKnowledgeFileActions({
    localize,
    displayFiles,
    selectedFiles,
    setSelectedFiles,
    editingTagsFileId,
    setEditingTagsFileId,
    setIsBatchTagging,
    queryClient,
    canMoveFile,
    deleteEntryIds,
    downloadEntryIds,
    showToast,
    confirm,
    selectedList,
    canBatchDelete,
    deletionScopeKey: JSON.stringify([
      currentFolderId,
      Array.from(selectedFiles).sort(),
      Array.from(deleteEntryIds).sort(),
      Array.from(renameEntryIds).sort(),
    ]),
    space,
    onDeleteFile,
    onBatchDeleteFiles,
    onEditTags,
  });
  const {
    handleBatchDownload,
    handleBatchTag,
    dropMoveToFolder,
    handleBatchMove,
    handleSingleDownload,
    handleBatchDelete,
    handleBatchRetry,
  } = fileActions;

  // Toolbar select-all state — uploading folder placeholders (no backend
  // identity) never count, mirroring handleSelectAll / handleSelectFile.

  // appears whenever ANY selected file is a pending similar document. The dialog is then
  // scoped to exactly the selected files (see handleProcessSimilar).
  const hasSimilarSelected = selectedList.some(
    (f) => f.has_similar && !f.is_multi_version && f.status === FileStatus.SUCCESS,
  );

  // Mobile only ever shows the list form — never the multi-column card grid.
  const effectiveViewMode: "card" | "list" = isH5 ? "list" : viewMode;
  // Search page starts empty: show results only once a keyword/tag search is active.
  const suppressList = searchMode && !isSearching;

  // Permission management is a single-target action: only with exactly one selected item,
  // and only when the user is allowed to manage its permission (permissionEntryIds is the
  // permission-probed set, so this respects the user's permission).
  const singleSelectedId = selectedFiles.size === 1 ? Array.from(selectedFiles)[0] : undefined;
  const canManageSinglePermission = !!singleSelectedId && permissionEntryIds.has(singleSelectedId);

  const { batchActions, inlineActions, overflowActions } = getKnowledgeBatchActions({
    selectedFiles,
    isAdmin,
    canEditSpace,
    versionManagementEnabled,
    handleProcessSimilar,
    handleManagePermission,
    hasFailedFiles,
    hasFoldersSelected,
    canBatchMove,
    canBatchDelete,
    canBatchDownload,
    canBatchTag,
    canBatchRetry,
    handleBatchDownload,
    handleBatchTag,
    handleBatchMove,
    handleSingleDownload,
    handleBatchDelete,
    handleBatchRetry,
    hasSimilarSelected,
    singleSelectedId,
    canManageSinglePermission,
    localize,
  });
  // The mobile bar replaces the AI dock only when a permitted action remains.
  const selectionActive = isH5 && batchActions.length > 0;
  useEffect(() => {
    onSelectionActiveChange?.(selectionActive);
  }, [selectionActive, onSelectionActiveChange]);

  // F034: drag-move wiring for the card grid (table view wires its own internally).
  const cardDrag = useKnowledgeMoveDrag({
    files: displayFiles,
    selectedFiles,
    onMoveToFolder: (folderId, items, folderName) => dropMoveToFolder(items, folderId, folderName),
  });

  return {
    ...filePermissions,
    providerUploads,
    canUploadFile,
    canUploadNativeExtras,
    canUploadFolder,
    canApplyUpload: providerUploads.canApplyUpload,
    ...applyActions,
    canCreateFolder,
    ...uploadActions,
    ...fileActions,
    ...cardColumns,
    localize,
    isH5,
    fileListScrollRevealRef,
    displayFiles,
    handleListScroll,
    searchQuery,
    searchTagIds,
    viewMode,
    setViewMode,
    selectedFiles,
    setSelectedFiles,
    statusFilter,
    sortBy,
    sortDirection,
    contextMenuOpen,
    setContextMenuOpen,
    contextMenuPosition,
    isAdmin,
    ensureSpaceActions,
    canShareSpace,
    canDeleteSpace,
    canManageMembers,
    canEditSpace,
    canReadSpaceTags,
    canReadSpace,
    canLeaveSpace,
    versionManagementEnabled,
    setVersionMgmtFile,
    setVersionHistoryFile,
    handleProcessSimilar,
    showShareInMenu,
    handleCopyShareLink,
    isSearching,
    listBottomStatus,
    fileInputAccept,
    handleSearch,
    handleStatusFilter,
    handleSort,
    handleSelectFile,
    handleManagePermission,
    handleSelectAll,
    selectableFiles,
    isAllSelectedOnPage,
    isSelectionIndeterminate,
    hasFailedFiles,
    hasFoldersSelected,
    canBatchMove,
    canBatchDelete,
    canBatchDownload,
    canBatchTag,
    canBatchRetry,
    hasSimilarSelected,
    effectiveViewMode,
    suppressList,
    selectionActive,
    batchActions,
    inlineActions,
    overflowActions,
    cardDrag,
    space,
    files,
    loading,
    loadError,
    onSearch,
    onFilterStatus,
    onSort,
    onNavigateFolder,
    onCreateFolder,
    onRenameFile,
    onEditTags,
    currentPath,
    onCancelCreateFolder,
    onGoKnowledgeSquare,
    onOpenSystemMenu,
    onToggleSpaceList,
    spaceListOpen,
    onEditSpace,
    onDeleteSpace,
    onLeaveSpace,
    onOpenSearch,
    searchMode,
    onCloseSearch,
    wikiOpen,
    openWiki: () => setWikiOpen(true),
    closeWiki: () => setWikiOpen(false),
    editingTagsFileId,
    isBatchTagging,
    spaceIdNum,
    versionMgmtFile,
    versionHistoryFile,
    similarDialogOpen,
    setSimilarDialogOpen,
    similarRestrictIds,
    setSimilarRestrictIds,
    handleVersionAction,
    permTarget,
    setPermTarget,
    showToast,
    currentFolderId,
    setContextMenuPosition,
    queryClient,
    canUseContextMenuActions,
    confirm,
    isStorageBlocked,
    refreshQuota,
    uploadSizeLimits,
    maxFileSizeMB,
    enableEtl4lm,
    allowedExtensions,
    onUploadFile,
    onUploadFolder,
    onDeleteFile,
    onDragStateChange,
    setEditingTagsFileId,
    setIsBatchTagging,
    selectedList,
    onBatchDeleteFiles,
    setSearchQuery,
    setSearchTagIds,
    setStatusFilter,
    setSortBy,
    setSortDirection,
    handleBatchDownload,
    handleBatchTag,
    handleBatchMove,
    handleSingleDownload,
    handleBatchDelete,
    handleBatchRetry,
    singleSelectedId,
    canManageSinglePermission,
  };
}

export type KnowledgeSpaceModel = ReturnType<typeof useKnowledgeSpaceDetail>;

export function KnowledgeSpaceContent(props: KnowledgeSpaceContentProps) {
  const localize = useLocalize();
  const { showToast } = useToastContext();
  const confirm = useConfirm();
  const model = useKnowledgeSpaceDetail(props, {
    localize,
    showToast,
    confirm,
  });
  return <KnowledgeSpacePresentation model={model} />;
}
