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
    enabled, refetchOnWindowFocus: true, staleTime: 0, retry: false,
  });
  const hydratedUser = useRef<string>();
  const restoring = useRef<TaskModeSkill[]>();
  const rows = catalog.isError ? undefined : catalog.data;
  useEffect(() => {
    if (!userId || !rows) return;
    const available = pickerSkills(rows);
    const hydrating = hydratedUser.current !== userId;
    const { selection, applied } = applyDefaultsOnce(
      hydrating ? readStoredArray<string>(`bs:${userId}:selectedSkills`) : selected.map((skill) => skill.name),
      readStoredArray<string>(`bs:${userId}:skillDefaultsApplied`),
      available.filter((skill) => skill.default_checked).map((skill) => skill.name),
      (name) => name,
    );
    writeStoredArray(`bs:${userId}:skillDefaultsApplied`, applied);
    const byName = new Map(available.map((skill) => [skill.name, skill]));
    const kept = selection.filter((name) => byName.has(name));
    hydratedUser.current = userId;
    if (hydrating) {
      const next = kept.map((name) => toSelected(byName.get(name)!));
      restoring.current = next;
      setSelected(next);
    } else if (kept.join('\n') !== selected.map((skill) => skill.name).join('\n')) {
      const current = new Map(selected.map((skill) => [skill.name, skill]));
      setSelected(kept.map((name) => current.get(name) ?? toSelected(byName.get(name)!)));
    }
  }, [userId, rows, selected, setSelected]);
  useEffect(() => {
    if (!userId || hydratedUser.current !== userId) return;
    if (restoring.current) {
      if (restoring.current !== selected) return;
      restoring.current = undefined;
    }
    writeStoredArray(`bs:${userId}:selectedSkills`, selected.map((skill) => skill.name));
  }, [userId, selected]);
}
