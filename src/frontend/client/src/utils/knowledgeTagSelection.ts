import type { SelectedOrgKb } from '~/store/modeltype';

/**
 * Since F118 every document knowledge base is a knowledge space. Selections saved
 * or handed over as the legacy 'org' kind are read as spaces, one entry per id.
 */
export function asKnowledgeSpaces<T extends SelectedOrgKb>(selections: T[]): T[] {
  const seen = new Set<string>();
  return selections.flatMap((item) => {
    if (seen.has(item.id)) return [];
    seen.add(item.id);
    return [item.type === 'space' ? item : { ...item, type: 'space' }];
  });
}

/** User-selected tags are fixed retrieval constraints, independent of model tool arguments. */
export function knowledgeSpaceTagFilters(selections: SelectedOrgKb[]): Record<string, number> | undefined {
  const tagged = selections.filter(item => item.type === 'space' && item.tag);
  if (!tagged.length) return undefined;
  return Object.fromEntries(tagged.map(item => [item.id, item.tag!.id]));
}
