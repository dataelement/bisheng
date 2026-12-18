import type { TaskModeSkill } from '~/store/linsight';

export function sameSkill(a: TaskModeSkill, b: TaskModeSkill) {
  return a.id != null && b.id != null ? a.id === b.id : a.name === b.name;
}

export function toggleSkill(selected: TaskModeSkill[], skill: TaskModeSkill) {
  const { id, name, display_name, description } = skill;
  // Only one bundle can occupy a directory for a given run.
  const rest = selected.filter((item) => item.name !== name);
  return selected.some((item) => sameSkill(item, skill))
    ? rest
    : [...rest, { id, name, display_name, description }];
}
