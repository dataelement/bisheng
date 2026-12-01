import { useSpaceExitStatus } from "../hooks/useSpaceExitStatus";
import type { UseKnowledgeSpaceHeaderOptions } from "./knowledgeSpaceTypes";
import { useState, useEffect, useMemo } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { KnowledgeFile, SpaceRole, VisibilityType } from "~/api/knowledge";
import { NotificationSeverity } from "~/common";
import { buildClientShareUrl } from "~/components/CopyShareLinkButton";
import {
  KNOWLEDGE_SPACE_ACTIONS,
  hasKnowledgeSpaceAction,
  useKnowledgeSpaceActions,
} from "../hooks/useKnowledgeSpacePermissions";
import { useAuthContext, useVersionManagementEnabled } from "~/hooks";
export function useKnowledgeSpaceHeader({
  selectedFiles,
  space,
  currentFolderId,
  onDeleteFile,
  localize,
  showToast,
}: UseKnowledgeSpaceHeaderOptions) {
  const isAdmin =
    space.role === SpaceRole.CREATOR || space.role === SpaceRole.ADMIN;
  const { actions: spaceActions, ensureSpaceActions } =
    useKnowledgeSpaceActions([space.id]);
  useEffect(() => {
    void ensureSpaceActions(space.id);
  }, [ensureSpaceActions, space.id]);
  const canShareSpace = hasKnowledgeSpaceAction(
    spaceActions,
    space.id,
    "share",
  );
  const { canExit } = useSpaceExitStatus(space.id);
  const canDeleteSpace = !canExit &&
    (space.role === SpaceRole.CREATOR || space.spaceKind === "department") &&
    hasKnowledgeSpaceAction(spaceActions, space.id, "delete");
  const canManageMembers = hasKnowledgeSpaceAction(
    spaceActions,
    space.id,
    "manage_permission",
  );
  const canEditSpace = hasKnowledgeSpaceAction(spaceActions, space.id, "edit");
  const canReadSpaceTags = hasKnowledgeSpaceAction(spaceActions, space.id, "visible");
  // `visible` is a base relation, not a registered action: the my-permissions
  // summary only reports the button actions a grant confers, so an owner/tenant
  // admin (authorized by identity, holding no grant rows) is answered with
  // edit/manage_permission/share/delete and never `visible`.
  //
  // A view-only member is the opposite case: they hold the base relation and no
  // button action at all, so the summary is an empty list and they looked like
  // they could not read the space — which hid every read-only surface (the Wiki
  // entrance, for one) from exactly the people the space was shared with. The
  // space payload itself reports `visible` (GET /space/{id}/info and the list),
  // so read access keys off that and falls back to any reported action.
  const canReadSpace =
    (space.actions ?? []).includes("visible") ||
    KNOWLEDGE_SPACE_ACTIONS.some((action) =>
      hasKnowledgeSpaceAction(spaceActions, space.id, action),
    );
  const canLeaveSpace = canExit;
  // ─── Version Management ──────────────────────────────────────────────
  const versionManagementEnabled = useVersionManagementEnabled();
  const { user } = useAuthContext();
  const queryClient = useQueryClient();
  const spaceIdNum = Number(space.id);
  const versionScopeKey = JSON.stringify([user?.id, user?.role, user?.tenant_id, space.id, currentFolderId, versionManagementEnabled]);
  const versionEpoch = useMemo(() => ({ scopeKey: versionScopeKey }), [versionScopeKey]);
  type VersionTarget = { epoch: typeof versionEpoch; file: KnowledgeFile } | null;
  const [managementTarget, setManagementTarget] = useState<VersionTarget>(null);
  const [historyTarget, setHistoryTarget] = useState<VersionTarget>(null);
  const versionMgmtFile = managementTarget?.epoch === versionEpoch ? managementTarget.file : null;
  const versionHistoryFile = historyTarget?.epoch === versionEpoch ? historyTarget.file : null;
  const setVersionMgmtFile = (file: KnowledgeFile | null) => setManagementTarget(file ? { epoch: versionEpoch, file } : null);
  const setVersionHistoryFile = (file: KnowledgeFile | null) => setHistoryTarget(file ? { epoch: versionEpoch, file } : null);

  const [similarDialogOpen, setSimilarDialogOpen] = useState(false);
  // File ids (KnowledgeFile.id) the similar-document dialog is scoped to — snapshotted

  const [similarRestrictIds, setSimilarRestrictIds] = useState<string[]>([]);

  // Open the similar-document dialog scoped to the currently selected files.
  const handleProcessSimilar = () => {
    setSimilarRestrictIds(Array.from(selectedFiles));
    setSimilarDialogOpen(true);
  };

  // Invalidate pending-similar and trigger file list refresh after any version action.
  const handleVersionAction = () => {
    queryClient.invalidateQueries({
      queryKey: ["pending-similar", spaceIdNum],
    });
    queryClient.invalidateQueries({ queryKey: ["file-versions"] });
    // Signal parent to reload file list (same pattern used by batch delete/retry).
    onDeleteFile("");
  };

  // Share = copy the space share link (mirrors the desktop CopyShareLinkButton);
  // only when the space is shareable and not private.
  const showShareInMenu =
    canShareSpace && space.visibility !== VisibilityType.PRIVATE;
  const handleCopyShareLink = async () => {
    try {
      await navigator.clipboard.writeText(
        buildClientShareUrl(`/knowledge/share/${space.id}`),
      );
      showToast({
        message: localize("com_knowledge.share_link_copied"),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch {
      showToast({
        message: localize("com_knowledge.share_link_copy_failed"),
        severity: NotificationSeverity.WARNING,
      });
    }
  };

  return {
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
  };
}
