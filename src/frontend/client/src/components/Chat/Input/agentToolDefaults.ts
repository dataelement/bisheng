/** Pure helpers for the agent tool selection; kept free of UI imports so tests stay light. */
import type { SelectedAgentTool } from "~/store/modeltype";
import type { AvailableToolGroup } from "./AgentToolSelector";

/** Array saved in localStorage; undefined when missing, invalid or unavailable. */
export function readStoredArray<T>(key: string): T[] | undefined {
  try {
    const value = JSON.parse(localStorage.getItem(key) ?? 'null');
    return Array.isArray(value) ? value : undefined;
  } catch {
    return undefined; // Invalid or unavailable storage resolves from the configured defaults.
  }
}

/** Save an array to localStorage; a failure keeps the in-session value only. */
export function writeStoredArray(key: string, value: unknown[]) {
  try { localStorage.setItem(key, JSON.stringify(value)); }
  catch { /* Without storage the choice lasts for this session only; harmless. */ }
}

export function isToolGroupEnabled(group: AvailableToolGroup) {
  return !group.children?.length || group.children.some(child => child.enabled !== false);
}

export function selectedToolGroup(group: AvailableToolGroup): SelectedAgentTool {
  return {
    id: group.id,
    name: group.name,
    description: group.description,
    children: (group.children || []).filter(child => child.enabled !== false).map(child => ({
      id: child.id,
      tool_key: child.tool_key,
      name: child.name,
      desc: child.desc || child.description,
    })),
  };
}

/**
 * Preselect each default once per account; tools and skills share this rule.
 * A default that is neither in the applied record nor in the current selection
 * is added; afterwards every current default is recorded as applied, so a
 * default the user unchecks stays unchecked. A snapshot saved before the
 * applied record existed (selection present, record missing) is kept as is.
 */
export function applyDefaultsOnce<T, K>(
  restored: T[] | undefined,
  applied: K[] | undefined,
  defaults: T[],
  keyOf: (item: T) => K,
): { selection: T[]; applied: K[] } {
  const defaultKeys = defaults.map(keyOf);
  const base = restored ?? [];
  const appliedKeys = new Set(applied ?? (restored === undefined ? [] : defaultKeys));
  const have = new Set(base.map(keyOf));
  const added = defaults.filter(item => !appliedKeys.has(keyOf(item)) && !have.has(keyOf(item)));
  return {
    selection: added.length ? [...base, ...added] : base,
    applied: Array.from(new Set([...appliedKeys, ...defaultKeys])),
  };
}

/** Default-checked tool groups, applied once per account (AC-29). */
export function applyToolDefaults(
  restored: SelectedAgentTool[] | undefined,
  applied: number[] | undefined,
  availableTools: AvailableToolGroup[],
): { selection: SelectedAgentTool[]; applied: number[] } {
  const defaults = availableTools
    .filter(group => group.default_checked && isToolGroupEnabled(group))
    .map(selectedToolGroup);
  return applyDefaultsOnce(restored, applied, defaults, group => group.id);
}

/**
 * Drop selected groups that are no longer turned on and narrow each kept group
 * to its current tools (AC-30). An empty catalog clears the selection.
 */
export function pruneToolSelection(
  selected: SelectedAgentTool[],
  availableTools: AvailableToolGroup[],
): SelectedAgentTool[] {
  const byId = new Map(availableTools.filter(isToolGroupEnabled).map(group => [group.id, group]));
  return selected.flatMap(group => {
    const current = byId.get(group.id);
    return current ? [selectedToolGroup(current)] : [];
  });
}
