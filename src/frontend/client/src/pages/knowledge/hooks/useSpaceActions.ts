import type { SpaceListCache } from "./useKnowledgeSpaceLists";
import { useKnowledgeDeletion } from "./useKnowledgeDeletion";
import { useQueryClient } from "@tanstack/react-query";
import {
  KnowledgeSpace,
  updateSpaceApi,
  unsubscribeSpaceApi,
  pinSpaceApi,
} from "~/api/knowledge";
import { NotificationSeverity } from "~/common";
import { useToastContext } from "~/Providers";
import { useLocalize } from "~/hooks";
import {
  createApiStatusError,
  extractApiErrorMessage,
  extractApiStatusCode,
} from "~/utils/apiStatusError";

const ORGANIZATION_GRANT_EXIT_DENIED_CODE = 18080;

interface UseSpaceActionsOptions {
  activeSpaceId?: string;
  createdSpaces: KnowledgeSpace[];
  joinedSpaces: KnowledgeSpace[];
  departmentSpaces: KnowledgeSpace[];
  onSpaceSelect: (space: KnowledgeSpace | null) => void;
  /** Refresh the active space's fields in place — keeps the folder being browsed. */
  onActiveSpaceUpdate: (space: KnowledgeSpace) => void;
}

/**
 * Extracts knowledge-space CRUD operations with optimistic-update logic
 * from KnowledgeSpaceSidebar, keeping the sidebar focused on UI.
 * Mirrors useChannelActions from the Subscription module.
 */
export function useSpaceActions({
  activeSpaceId,
  createdSpaces,
  joinedSpaces,
  departmentSpaces,
  onSpaceSelect,
  onActiveSpaceUpdate,
}: UseSpaceActionsOptions) {
  const localize = useLocalize();
  const { showToast } = useToastContext();
  const queryClient = useQueryClient();

  const updateAllCaches = (updater: (list: KnowledgeSpace[]) => KnowledgeSpace[]) => {
    queryClient.setQueriesData<SpaceListCache>({
      queryKey: ["knowledgeSpaces"], predicate: (query) => query.queryKey[1] !== "search",
    }, (old) => {
      if (!old) return old;
      const rows = old.pages.map((page) => updater(page.rows));
      const removed = old.pages.reduce((n, page, i) => n + page.rows.length - rows[i].length, 0);
      return {
        ...old,
        pages: old.pages.map((page, i) => ({ ...page, rows: rows[i], total: page.total - removed })),
      };
    });
  };

  // ── Rename space (double-click inline edit) ──

  const handleUpdateSpace = async (space: KnowledgeSpace) => {
    // Optimistic update
    updateAllCaches((list) => list.map((s) => (s.id === space.id ? space : s)));
    if (activeSpaceId === space.id) {
      onActiveSpaceUpdate(space);
    }

    try {
      await updateSpaceApi(space.id, {
        name: space.name,
        description: space.description,
        icon: space.icon,
        auth_type: space.visibility,
      });
      void queryClient.invalidateQueries({ queryKey: ["knowledgeSpaces", "search"] });
      showToast({
        message: localize("com_knowledge.space_updated"),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch {
      // Rollback on failure
      queryClient.invalidateQueries({ queryKey: ["knowledgeSpaces"] });
      showToast({
        message: localize("com_knowledge.update_space_failed"),
        severity: NotificationSeverity.WARNING,
      });
    }
  };

  // ── Delete space ──

  const deletion = useKnowledgeDeletion(JSON.stringify([activeSpaceId, "space-list"]));
  const handleDeleteSpace = async (spaceId: string) => {
    if (!(await deletion.open({ spaceId: Number(spaceId), kind: "delete" }))) return;
    const remaining = [...createdSpaces, ...joinedSpaces, ...departmentSpaces].filter(
      (space) => space.id !== spaceId,
    );
    updateAllCaches((list) => list.filter((space) => space.id !== spaceId));
    if (activeSpaceId === spaceId) onSpaceSelect(remaining[0] ?? null);
    void queryClient.invalidateQueries({ queryKey: ["knowledgeSpaces"] });
    showToast({
      message: localize("com_knowledge.space_deleted"),
      severity: NotificationSeverity.SUCCESS,
    });
  };

  // ── Leave (unsubscribe from) space ──

  const handleLeaveSpace = async (spaceId: string) => {
    const previousActive = joinedSpaces.find((space) => space.id === spaceId);
    const nextActive = joinedSpaces.find((space) => space.id !== spaceId) ?? createdSpaces[0] ?? null;

    try {
      const response = await unsubscribeSpaceApi(spaceId);
      const exitCode = extractApiStatusCode(response);
      if (exitCode && exitCode !== 200) {
        throw createApiStatusError(response);
      }
      updateAllCaches((list) => list.filter((space) => space.id !== spaceId));
      if (activeSpaceId === spaceId) {
        onSpaceSelect(nextActive);
      }
      queryClient.invalidateQueries({ queryKey: ["knowledgeSpaces"] });
      showToast({
        message: localize("com_knowledge.exited_space"),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch (e) {
      const errorCode = extractApiStatusCode(e);
      if (activeSpaceId === spaceId && previousActive) {
        onSpaceSelect(previousActive);
      }
      if (errorCode !== ORGANIZATION_GRANT_EXIT_DENIED_CODE) {
        queryClient.invalidateQueries({ queryKey: ["knowledgeSpaces", "joined"] });
      }
      const message =
        errorCode === ORGANIZATION_GRANT_EXIT_DENIED_CODE
          ? localize("com_knowledge.organization_grant_exit_blocked")
          : extractApiErrorMessage(e) || localize("com_knowledge.exit_space_failed");
      showToast({ message, severity: NotificationSeverity.WARNING });
    } finally {
      // A changed grant may reject execution; refresh both card and detail eligibility.
      void queryClient.invalidateQueries({
        predicate: (query) => query.queryKey[0] === "space-exit-status" &&
          query.queryKey[query.queryKey.length - 1] === spaceId,
      });
    }
  };

  // ── Pin / Unpin space ──

  const handlePinSpace = async (
    spaceId: string,
    pinned: boolean,
    type: "created" | "joined" | "department",
  ) => {
    const targetList =
      type === "created" ? createdSpaces : type === "department" ? departmentSpaces : joinedSpaces;
    if (pinned && targetList.filter((s) => s.isPinned).length >= 5) {
      showToast({
        message: localize("com_knowledge.pin_limit_reached"),
        severity: NotificationSeverity.INFO,
      });
      return;
    }

    // Optimistic update
    const updater = (list: KnowledgeSpace[]) =>
      list.map((s) => (s.id === spaceId ? { ...s, isPinned: pinned } : s));
    updateAllCaches(updater);

    if (activeSpaceId === spaceId) {
      const space = targetList.find((s) => s.id === spaceId);
      if (space) onActiveSpaceUpdate({ ...space, isPinned: pinned });
    }

    try {
      await pinSpaceApi(spaceId, pinned);
      queryClient.invalidateQueries({ queryKey: ["knowledgeSpaces"] });
      showToast({
        message: pinned ? localize("com_knowledge.pinned") : localize("com_knowledge.unpinned"),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch {
      // Rollback
      const rollback = (list: KnowledgeSpace[]) =>
        list.map((s) => (s.id === spaceId ? { ...s, isPinned: !pinned } : s));
      updateAllCaches(rollback);
      if (activeSpaceId === spaceId) {
        const space = targetList.find((s) => s.id === spaceId);
        if (space) onActiveSpaceUpdate({ ...space, isPinned: !pinned });
      }
      showToast({
        message: localize("com_knowledge.operation_failed"),
        severity: NotificationSeverity.WARNING,
      });
    }
  };

  return {
    deletion,
    handleUpdateSpace,
    handleDeleteSpace,
    handleLeaveSpace,
    handlePinSpace,
  };
}
