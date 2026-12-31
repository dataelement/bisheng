export const groups = ['sidebar', 'more', 'hidden'] as const
export type Group = (typeof groups)[number]
export interface Entry {
  kind: 'builtin' | 'hosted' | 'external'
  id: string
  group: Group
  label: string
  icon: string
  name?: string
  logo?: string
  online?: boolean
}
export interface Snapshot {
  tenant_id: number
  tenant_name?: string | null
  inherit_preview?: Entry[] | null
  revision: string
  published: Entry[]
  draft: Entry[] | null
  inherited: boolean
}
export const keyOf = (item: Entry) => item.kind + ':' + item.id
export function serialized({ id, kind, group, label, icon }: Entry) {
  return { id, kind, group, label, icon }
}
export function move(rows: Entry[], source: Entry, group: Group, before?: Entry, after = false) {
  if (source === before) return rows
  const next = rows.filter((row) => row !== source)
  const index = before ? next.indexOf(before) + (after ? 1 : 0) : next.length
  next.splice(index, 0, { ...source, group })
  return next
}
export const builtinLabels: Record<string, string> = {
  knowledge_space: 'menu.workbench2',
  subscription: 'menu.workbench1',
  apps: 'menu.workbenchApps',
  capabilities: 'menu.capabilities',
  square: 'menu.square',
}
export function defaults(rows: Entry[]): Entry[] {
  return groups.flatMap((group) => [
    ...Object.keys(builtinLabels)
      .filter((id) => (['square', 'capabilities'].includes(id) ? 'more' : 'sidebar') === group)
      .map((id): Entry => ({ id, group, kind: 'builtin', icon: '', label: '' })),
    ...rows.filter((row) => row.group === group && row.kind !== 'builtin'),
  ])
}

export const visible = (rows: Entry[]) => rows.filter((row) => row.group !== 'hidden' && row.online !== false)
export const layoutKey = (rows: Entry[]) =>
  JSON.stringify(groups.map((group) => rows.filter((row) => row.group === group).map(serialized)))

// Compare the stable subsequence inside each group. Adding one item must not
// highlight every item below it. Prefer the original positions on a tie.
export function reordered(before: Entry[], after: Entry[]) {
  const moved = new Set<string>()
  for (const group of groups) {
    const ids = (rows: Entry[]) => rows.filter((row) => row.group === group).map(keyOf)
    const a = ids(before),
      b = ids(after)
    const chains: { rank: number; score: number; ids: string[] }[] = []
    const seed = { rank: -1, score: 0, ids: [] as string[] }
    const best = (limit: number) =>
      chains.reduce((top, curr) => (curr.rank < limit && curr.score > top.score ? curr : top), seed)
    b.forEach((key, index) => {
      const rank = a.indexOf(key)
      if (rank < 0) return
      const prev = best(rank)
      chains.push({ rank, score: prev.score + (rank === index ? a.length + 1 : 1), ids: [...prev.ids, key] })
    })
    const kept = best(Infinity).ids
    for (const key of a) if (b.includes(key) && !kept.includes(key)) moved.add(key)
  }
  return moved
}
