import type { TaskModeSkill } from '~/store/linsight';

export function toggleSkill(selected: TaskModeSkill[], { name, display_name, description }: TaskModeSkill) {
  return selected.some((item) => item.name === name)
    ? selected.filter((item) => item.name !== name)
    : [...selected, { name, display_name, description }];
}
