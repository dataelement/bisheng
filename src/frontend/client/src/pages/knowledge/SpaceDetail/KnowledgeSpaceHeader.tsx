import { knowledgePathWithTab } from "../knowledgeListNavigation";
import { Dropdown, DropdownItem, DropdownSeparator } from "@bisheng/ui";

import { Tooltip as SharedTooltip } from "@bisheng/ui";
import { CircleHelp, FolderPlus, FolderUp, Link2 } from "lucide-react";
import { Outlined } from "bisheng-icons";
import { KnowledgeSpace, VisibilityType } from "~/api/knowledge";


import { useLocation, useNavigate } from "react-router-dom";

import { SpaceBreadcrumb } from "./SpaceBreadcrumb";
import { SpaceActionMenuItems, getSpaceActionFlags } from "./SpaceActionMenuItems";
import { CopyShareLinkButton } from "~/components/CopyShareLinkButton";
import { useLocalize } from "~/hooks";
import { knowledgeUploadCapabilities } from "../knowledgeUploadCapabilities";
import { useRecoilValue } from "recoil";
import { bishengConfState } from "~/pages/appChat/store/atoms";
import desktopLayout from "./KnowledgeSpaceLayout.module.css";

/**
 * Space header: location trail (space anchor + folder path, with the space action
 * menu hanging off the first segment) on the left, share / batch / add actions on
 * the right. Search, filter, sort and the view toggle used to live here too; they
 * moved into FileListToolbar so list and card views share one bar (Figma 13198:75829).
 */
interface KnowledgeSpaceHeaderProps {
  space: KnowledgeSpace;
  wikiEntry?: React.ReactNode;
  currentPath: Array<{ id?: string; name: string }>;
  onNavigateFolder: (folderId?: string) => void;
  isSearching: boolean;
  onCreateFolder: () => void;
  onTriggerUpload: () => void;
  onTriggerUploadFolder: () => void;
  onTriggerWebLink: () => void;
  canCreateFolder?: boolean;
  canUploadFile?: boolean;
  canUploadNativeExtras?: boolean;
  canUploadFolder?: boolean;
  /** F027: the caller may not upload directly but may apply for approval. */
  canApplyUpload?: boolean;
  onApplyUpload?: () => void;
  onApplyUploadFolder?: () => void;

  // Batch Operation Props
  selectedCount: number;
  hasFoldersSelected: boolean;
  hasFailedFiles: boolean;
  onClearSelection: () => void;
  onBatchDownload: () => void;
  canBatchDownload?: boolean;
  canBatchTag?: boolean;
  canBatchRetry?: boolean;
  onBatchTag: () => void;
  onBatchRetry: () => void;
  onBatchDelete: () => void;
  canBatchDelete?: boolean;
  /** F034: batch-move selected files/folders. Shown when provided. */
  onBatchMove?: () => void;
  /** F034: whether the current selection can be moved (no uploading placeholders + move permission). */
  canBatchMove?: boolean;
  onGoKnowledgeSquare?: () => void;
  canShareSpace?: boolean;
  /** Version management: gates the "process similar documents" entry + per-row version actions. */
  versionManagementEnabled?: boolean;
  /** True when the current selection contains at least one pending similar document. */
  hasSimilarSelected?: boolean;
  /** Opens the similar-document processing dialog (restricted to the current selection). */
  onProcessSimilar?: () => void;
  /** Whether the current user can manage space permissions. */
  canManageMembers?: boolean;

  // ── Space-level actions (breadcrumb menu; available at every folder depth) ──
  /** Opens the space settings page/drawer. */
  onOpenSettings?: () => void;
  /** Deletes the space (owns its own confirm) and returns to the space list. */
  onDeleteSpace?: () => void;
  /** Leaves a joined space (owns its own confirm). */
  onLeaveSpace?: () => void;
  canEditSpace?: boolean;
  canDeleteSpace?: boolean;
  canLeaveSpace?: boolean;
}

export function KnowledgeSpaceHeader({
  space,
  wikiEntry,
  currentPath,
  onNavigateFolder,
  isSearching,
  onCreateFolder,
  onTriggerUpload,
  onTriggerUploadFolder,
  onTriggerWebLink,
  canCreateFolder = false,
  canUploadFile = false,
  canUploadNativeExtras = false,
  canUploadFolder = false,
  canApplyUpload = false,
  onApplyUpload,
  onApplyUploadFolder,
  onBatchDownload,
  canBatchDownload = false,
  canBatchTag = false,
  canBatchRetry = false,
  onBatchTag,
  onBatchRetry,
  onBatchDelete,
  canBatchDelete = false,
  onBatchMove,
  canBatchMove = false,
  canShareSpace = false,
  versionManagementEnabled = false,
  hasSimilarSelected = false,
  onProcessSimilar,
  canManageMembers = false,
  onOpenSettings,
  onDeleteSpace,
  onLeaveSpace,
  canEditSpace = false,
  canDeleteSpace = false,
  canLeaveSpace = false,
}: KnowledgeSpaceHeaderProps) {
  const localize = useLocalize();
  const navigate = useNavigate();
  const location = useLocation();
  const bishengConfig = useRecoilValue(bishengConfState);

  const showShare = canShareSpace && space.visibility !== VisibilityType.PRIVATE;
  const spaceActions = {
    space,
    onOpenSettings,
    onDeleteSpace,
    onLeaveSpace,
    canEditSpace,
    canManageMembers,
    canDeleteSpace,
    canLeaveSpace,
  };
  // Root only: deeper in, the same actions hang off the breadcrumb's space
  // segment, and a second copy up here would read as the current folder's.
  // Also hidden when every row is permission-gated away — an empty menu.
  const showSpaceSettingsButton = currentPath.length === 0 && getSpaceActionFlags(spaceActions).hasAny;
  const showAddMenu = canCreateFolder || canUploadFile || canUploadFolder || canApplyUpload;
  const showProcessSimilar = Boolean(
    versionManagementEnabled && canEditSpace && hasSimilarSelected && onProcessSimilar,
  );
  const showBatchMove = Boolean(onBatchMove) && canBatchMove;
  const hasBatchMenu =
    showProcessSimilar ||
    canBatchDownload ||
    canBatchTag ||
    canBatchRetry ||
    showBatchMove ||
    canBatchDelete;
  // Filter / sort / search / view-toggle all moved into FileListToolbar.
  const showToolbarActions = showAddMenu || hasBatchMenu;
  // The danger row gets its own group only when something sits above it.
  const hasBatchActionsAboveDelete =
    showProcessSimilar || canBatchDownload || canBatchTag || canBatchRetry || showBatchMove;

  const batchAndAddActions = showToolbarActions && (
    <div className="flex shrink-0 items-center gap-2">
      {hasBatchMenu && (
        <Dropdown
          align="end"
          menu={
            <>
              {showProcessSimilar && (
                <DropdownItem onSelect={onProcessSimilar} icon={<Outlined.FileSearch />}>
                  {localize("com_knowledge.version.header_process_similar_label")}
                </DropdownItem>
              )}
              {canBatchDownload && (
                <DropdownItem onSelect={onBatchDownload} icon={<Outlined.Download />}>
                  {localize("com_knowledge.batch_download")}
                </DropdownItem>
              )}
              {canBatchTag && (
                <DropdownItem onSelect={onBatchTag} icon={<Outlined.Tag />}>
                  {localize("com_knowledge.batch_add_tags")}
                </DropdownItem>
              )}
              {canBatchRetry && (
                <DropdownItem onSelect={onBatchRetry} icon={<Outlined.Refresh />}>
                  {localize("com_knowledge.batch_retry")}
                </DropdownItem>
              )}
              {showBatchMove && (
                <DropdownItem onSelect={onBatchMove} icon={<Outlined.MoveToFolder />}>
                  {localize("com_knowledge.move")}
                </DropdownItem>
              )}
              {canBatchDelete && (
                <>
                  {hasBatchActionsAboveDelete && <DropdownSeparator />}
                  <DropdownItem danger onSelect={onBatchDelete} icon={<Outlined.Delete />}>
                    {localize("com_knowledge.batch_delete")}
                  </DropdownItem>
                </>
              )}
            </>
          }
        >
          <button
            type="button"
            className="inline-flex h-8 shrink-0 items-center justify-center gap-0.5 rounded-md border border-border-base bg-white px-3 text-sm font-normal text-text-2 transition-colors hover:bg-fill-1"
          >
            {localize("com_knowledge.batch_operation")}
            <Outlined.Down className="size-4" />
          </button>
        </Dropdown>
      )}
      {showAddMenu && (
        <Dropdown
          align="end"
          disabled={isSearching}
          menu={
            <>
              {canCreateFolder && (
                <DropdownItem onSelect={onCreateFolder} icon={<FolderPlus />}>
                  {localize("com_knowledge.new_folder")}
                </DropdownItem>
              )}
              {canUploadFile && (
                <>
                  <DropdownItem onSelect={onTriggerUpload} icon={<Outlined.Upload />}>
                    <span className="flex min-w-0 items-center">
                      <span className="min-w-0 truncate">{localize("com_knowledge.upload_file")}</span>
                      <SharedTooltip
                        content={localize(
                          bishengConfig?.enable_media_upload
                            ? "com_knowledge.upload_file_types_tip"
                            : "com_knowledge.upload_file_types_tip_without_media",
                        )}
                        side="top"
                      >
                        <span
                          className="ml-auto inline-flex size-4 shrink-0 items-center justify-center text-[#8a94a6]"
                          onClick={(event) => event.stopPropagation()}
                          onPointerDown={(event) => event.stopPropagation()}
                        >
                          <CircleHelp className="size-3.5" />
                        </span>
                      </SharedTooltip>
                    </span>
                  </DropdownItem>
                  {canUploadNativeExtras && knowledgeUploadCapabilities.webLink && (
                    <DropdownItem onSelect={onTriggerWebLink} icon={<Link2 />}>
                      {localize("com_knowledge.web_link")}
                    </DropdownItem>
                  )}
                </>
              )}
              {canUploadFolder && (
                <DropdownItem onSelect={onTriggerUploadFolder} icon={<FolderUp />}>
                  {localize("com_knowledge.upload_folder")}
                </DropdownItem>
              )}
              {canApplyUpload && (
                <>
                  {/* A viewer's two entries: one batch of files, or one directory
                      tree. Both go to approval; the list stays empty until an
                      approver decides. */}
                  <DropdownItem onSelect={onApplyUpload} icon={<Outlined.Upload />}>
                    {localize("com_knowledge.apply_upload")}
                  </DropdownItem>
                  <DropdownItem onSelect={onApplyUploadFolder} icon={<FolderUp />}>
                    {localize("com_knowledge.apply_upload_folder")}
                  </DropdownItem>
                </>
              )}
            </>
          }
        >
          <button
            type="button"
            disabled={isSearching}
            className="inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-md border border-border-base bg-white px-4 text-sm text-text-1 transition-colors hover:bg-fill-1 disabled:cursor-not-allowed disabled:text-text-4 disabled:hover:bg-transparent"
          >
            {localize("com_knowledge.add_new")}
            <Outlined.Down className="size-4" />
          </button>
        </Dropdown>
      )}
    </div>
  );

  return (
    <div className={`${desktopLayout.header} flex min-h-8 items-center justify-between gap-3 px-4 pb-4 pt-4 max-[767px]:gap-2 max-[767px]:pb-3`}>
      {/* 左侧：返回 + 位置面包屑。首段永远是空间本身，空间级操作挂在它的下拉里，
                所以下钻到任意层级都不会丢失「我在哪个空间」和空间级操作（设计稿 11772:70584） */}
      {/* -ml-2 pulls the whole group 8px left on its own, without touching the
                row's px-4 — that padding is shared with the right-hand actions, so
                shrinking it there would drag those 8px right along with it. */}
      <div className="-ml-2 flex min-w-0 flex-1 items-center gap-1 text-sm">
        {/* This header is desktop-only, including when the DSH pane is narrow. */}
        <button
          type="button"
          onClick={() => {
            if (currentPath.length === 0) {
              navigate(knowledgePathWithTab("/knowledge", location.search));
              return;
            }
            const parent = currentPath[currentPath.length - 2];
            onNavigateFolder(parent?.id);
          }}
          aria-label={localize("com_ui_go_back")}
          className="inline-flex size-8 shrink-0 items-center justify-center rounded-md p-2 text-text-2 transition-colors hover:bg-fill-1"
        >
          <Outlined.ArrowLeft className="size-4" />
        </button>
        <div className="mx-1 h-4 w-px shrink-0 bg-border-base" aria-hidden />
        <SpaceBreadcrumb
          space={space}
          currentPath={currentPath}
          onNavigateFolder={onNavigateFolder}
          onOpenSettings={onOpenSettings}
          onDeleteSpace={onDeleteSpace}
          onLeaveSpace={onLeaveSpace}
          canEditSpace={canEditSpace}
          canManageMembers={canManageMembers}
          canDeleteSpace={canDeleteSpace}
          canLeaveSpace={canLeaveSpace}
        />
      </div>

      {/* 右侧：分享 + 设置 + 批量操作 + 新增。搜索/筛选/排序/视图切换已移入 FileListToolbar */}
      <div className="flex shrink-0 items-center gap-3">
        {wikiEntry}
        {showShare && (
          <CopyShareLinkButton
            iconOnly
            variant="outline"
            sharePath={`/knowledge/share/${space.id}`}
            successMessage={localize("com_knowledge.share_link_copied")}
            errorMessage={localize("com_knowledge.copy_failed_retry")}
            className="size-8 shrink-0 rounded-md border border-[#ebebeb] bg-white p-0 transition-colors hover:bg-fill-1"
            icon={<Outlined.Share className="size-4 text-text-2" />}
            aria-label={localize("com_knowledge.share")}
          />
        )}
        {showSpaceSettingsButton && (
          <Dropdown  align="end" menu={<>
              <SpaceActionMenuItems {...spaceActions} />
             </>}>
              <button
                type="button"
                aria-label={localize("com_knowledge.space_settings")}
                className="inline-flex size-8 shrink-0 items-center justify-center rounded-md border border-border-base bg-white text-text-2 transition-colors hover:bg-fill-1 data-[state=open]:bg-fill-1"
              >
                <Outlined.MoreCircle className="size-4" />
              </button>
             </Dropdown>
        )}
        {batchAndAddActions}
      </div>
    </div>
  );
}
