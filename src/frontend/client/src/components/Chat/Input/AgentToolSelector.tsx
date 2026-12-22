/**
 * Tool selection state for the daily chat composer menu (ComposerToolPicker).
 *
 * Selection is per tool group. Backend still dispatches at child level, so each
 * parent's children[] are flattened into leaf-level entries at request time
 * (see useAiChat).
 */

import { useEffect, useMemo, useRef } from "react";
import { useRecoilState } from "recoil";
import { useAuthContext } from "~/hooks";
import store from "~/store";
import { taskModeSkillsState } from "~/store/linsight";
import type { SelectedAgentTool } from "~/store/modeltype";
import { useSkillPreferences } from "./useSkillPreferences";
import { applyToolDefaults, isToolGroupEnabled, pruneToolSelection, readStoredArray, selectedToolGroup } from "./agentToolDefaults";

export { applyToolDefaults, isToolGroupEnabled };

// Shape of a leaf tool inside a parent group's `children[]`.
interface ChildTool {
  id: number;
  name?: string;
  tool_key: string;
  enabled?: boolean;
  desc?: string;
  description?: string;
}

// Shape of each parent group in bsConfig.tools (workstation config), mirrors
// safe user-facing catalog: hierarchical parent with available children.
export interface AvailableToolGroup {
  id: number;
  name: string;
  is_preset?: number;
  description?: string;
  default_checked?: boolean;
  usage_mode?: "optional" | "default" | "auto";
  children?: ChildTool[];
}

function labelForGroup(group: AvailableToolGroup, localize: (key: string) => string) {
  if (group.is_preset === 1 && (group.children ?? []).some(
    (child) => ["image_generation", "dalle_image_generator"].includes(child.tool_key),
  )) return localize("tool:tools.image_generation.name");
  const isImageView =
    group.name === "Image View" ||
    (group.children ?? []).some((child) => child.tool_key === "image_view");
  if (isImageView) return localize("com_tools.image_view");
  return group.name;
}

export interface AgentToolSelection {
  /** At least one tool group is switched on. */
  isActive: boolean;
  isChecked: (id: number) => boolean;
  toggle: (group: AvailableToolGroup) => void;
}

/**
 * Mounted once by the authenticated layout, above cached and uncached pages.
 * The layout also keeps the bsConfig query mounted; that query does not refetch
 * on mount, so only this always-mounted owner makes an availability change on
 * the capability page reach the composer without a reload (AC-21).
 *
 * Every catalog change preselects new defaults once (AC-24, AC-29) and prunes
 * groups that are no longer turned on (AC-30). An undefined catalog (loading or
 * failed) leaves the selection alone; an empty one clears it.
 */
export function useAgentToolPreferences(availableTools?: AvailableToolGroup[]) {
  const [selected, setSelected] = useRecoilState(store.selectedAgentTools);
  const { user } = useAuthContext();
  const userId = user?.id === undefined ? undefined : String(user.id);
  const restoring = useRef<{ userId: string; value: typeof selected }>();
  const hydratedUser = useRef<string>();
  useEffect(() => {
    if (!userId || !availableTools) return;
    const hydrating = hydratedUser.current !== userId;
    const { selection, applied } = applyToolDefaults(
      hydrating ? readStoredArray<SelectedAgentTool>(`bs:${userId}:selectedAgentTools`) : selected,
      readStoredArray<number>(`bs:${userId}:agentToolDefaultsApplied`),
      availableTools,
    );
    try { localStorage.setItem(`bs:${userId}:agentToolDefaultsApplied`, JSON.stringify(applied)); }
    catch { /* Without storage the defaults are applied again next session; harmless. */ }
    const next = pruneToolSelection(selection, availableTools);
    hydratedUser.current = userId;
    if (hydrating) {
      restoring.current = { userId, value: next };
      setSelected(next);
    } else if (JSON.stringify(next) !== JSON.stringify(selected)) {
      setSelected(next);
    }
  }, [userId, availableTools, selected, setSelected]);
  useEffect(() => {
    if (!userId || hydratedUser.current !== userId) return;
    if (restoring.current) {
      if (restoring.current.value !== selected) return;
      restoring.current = undefined;
    }
    try { localStorage.setItem(`bs:${userId}:selectedAgentTools`, JSON.stringify(selected)); }
    catch { /* Keep the in-session choice when browser storage is unavailable. */ }
  }, [userId, selected]);
}

/** The layout's owner of the daily skill selection; wires the existing atom into useSkillPreferences. */
export function useDailySkillPreferences(enabled: boolean) {
  useSkillPreferences(enabled, useRecoilState(taskModeSkillsState("new")));
}

/** Checked state and toggling for the composer tool menu; pruning lives in useAgentToolPreferences. */
export function useAgentToolSelection(): AgentToolSelection {
  const [selected, setSelected] = useRecoilState(store.selectedAgentTools);
  const checkedIds = useMemo(() => new Set(selected.map((g) => g.id)), [selected]);
  const isChecked = (id: number) => checkedIds.has(id);
  const toggle = (group: AvailableToolGroup) => {
    if (!isToolGroupEnabled(group)) return;
    if (isChecked(group.id)) {
      setSelected(selected.filter((g) => g.id !== group.id));
    } else {
      setSelected([
        ...selected,
        selectedToolGroup(group),
      ]);
    }
  };

  return { isActive: selected.length > 0, isChecked, toggle };
}

export { labelForGroup };
