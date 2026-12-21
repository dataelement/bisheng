import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getSelectableSkills, pickerSkills, type SelectableSkill } from '~/api/linsight';
import { useAuthContext } from '~/hooks';
import type { TaskModeSkill } from '~/store/linsight';
import { applyDefaultsOnce, readStoredArray, writeStoredArray } from './agentToolDefaults';

/** Same key and options as the composer's own query, so they share one cache entry. */
export const SELECTABLE_SKILLS_KEY = ['linsightSelectableSkills'];

function toSelected(skill: SelectableSkill): TaskModeSkill {
  return { id: skill.id, name: skill.name, display_name: skill.display_name, description: skill.description };
}

/**
 * Per-account skill selection: restore it after a reload, preselect each
 * default once (AC-29) and drop skills that are no longer turned on (AC-30).
 *
 * Mounted once by the authenticated layout, which also passes the existing
 * selection state in (Recoil is frozen, so this file does not import it).
 * Keeping the selectable query mounted there means a switch flipped on the
 * capability page reaches the composer's skill picker without a reload (AC-21).
 * An undefined catalog (loading or failed) leaves the selection alone.
 */
export function useSkillPreferences(
  enabled: boolean,
  [selected, setSelected]: [TaskModeSkill[], (next: TaskModeSkill[]) => void],
) {
  const { user } = useAuthContext();
  const userId = user?.id === undefined ? undefined : String(user.id);
  const catalog = useQuery({
    queryKey: SELECTABLE_SKILLS_KEY, queryFn: getSelectableSkills,
    enabled, refetchOnWindowFocus: false, staleTime: 0, retry: false,
  });
  const hydratedUser = useRef<string>();
  const restoring = useRef<TaskModeSkill[]>();
  const rows = catalog.isError ? undefined : catalog.data;
  useEffect(() => {
    if (!userId || !rows) return;
    const available = pickerSkills(rows);
    const hydrating = hydratedUser.current !== userId;
    const byName = new Map(available.map((skill) => [skill.name, skill]));
    const byId = new Map(available.map((skill) => [skill.id, skill]));
    const stored = hydrating ? readStoredArray<string>(`bs:${userId}:selectedSkills`) : undefined;
    const restored = hydrating ? stored?.map((key) => {
      if (typeof key !== 'string') return undefined;
      const [name, id] = key.split(':');
      const row = id ? byId.get(Number(id)) : byName.get(name);
      return row?.name === name ? row : undefined;
    }) : selected.map((item) => item.id == null ? byName.get(item.name) : byId.get(item.id));
    const { selection, applied } = applyDefaultsOnce(
      restored?.filter((skill): skill is SelectableSkill => !!skill),
      readStoredArray<string>(`bs:${userId}:skillDefaultsApplied`),
      available.filter((skill) => skill.default_checked),
      (skill) => skill.name,
    );
    writeStoredArray(`bs:${userId}:skillDefaultsApplied`, applied);
    hydratedUser.current = userId;
    if (hydrating || selection.length !== selected.length || selection.some((skill, i) =>
      skill.id !== selected[i].id || skill.name !== selected[i].name || skill.display_name !== selected[i].display_name
    )) {
      const next = selection.map(toSelected);
      restoring.current = next;
      setSelected(next);
    }
  }, [userId, rows, selected, setSelected]);
  useEffect(() => {
    if (!userId || hydratedUser.current !== userId) return;
    if (restoring.current) {
      if (restoring.current !== selected) return;
      restoring.current = undefined;
    }
    writeStoredArray(`bs:${userId}:selectedSkills`, selected.map((skill) => {
      const repeated = rows?.some((row) => row.name === skill.name && row.id !== skill.id);
      return repeated && skill.id != null ? `${skill.name}:${skill.id}` : skill.name;
    }));
  }, [userId, selected, rows]);
}
