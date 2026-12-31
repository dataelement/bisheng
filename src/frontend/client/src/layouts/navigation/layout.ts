export type Group = 'sidebar' | 'more';
export type Entry = {
  id: string;
  kind: 'builtin' | 'hosted' | 'external';
  group: Group;
  access: 'granted' | 'apply';
  label: string;
  icon: string;
  slug?: string;
};
export type Navigation = {
  tenant_id: number;
  user_id: number;
  revision: string;
  entries: Entry[];
  web_menu: string[];
  menu_approval_mode_workbench: boolean;
};
type Position = { index: number; before?: string; after?: string };
export type Move = Position & { key: string; group: Group };
export const entryKey = (entry: Entry) => entry.kind + ':' + entry.id;

export function parseLayout(value: string | null): Move[] {
  if (!value) return [];
  try {
    const data: unknown = JSON.parse(value);
    return Array.isArray(data) ? data.filter(item => item && typeof item.key === 'string'
      && ['sidebar', 'more'].includes(item.group) && Number.isSafeInteger(item.index) && item.index >= 0) : [];
  } catch {
    return [];
  }
}

// Preferences contain positions only. Never restore metadata or grants from storage.
export function applyLayout(entries: Entry[], preferences: Move[]) {
  const moved = new Set(preferences.map(change => change.key));
  const byKey = new Map(entries.map(entry => [entryKey(entry), entry]));
  const untouched = entries.filter(entry => !moved.has(entryKey(entry)));
  const groups = { sidebar: untouched.filter(item => item.group === 'sidebar'), more: untouched.filter(item => item.group === 'more') };
  for (const group of ['sidebar', 'more'] as const) {
    const target = groups[group];
    const moves = preferences.filter(pref => pref.group === group).sort((a, b) => a.index - b.index);
    // Adjacent personal moves share two outside anchors. Replaying them one at
    // a time can split or reverse them when the company swaps those anchors.
    let floor = 0;
    let block: Entry[] = [];
    let first: Move | undefined;
    for (const [index, change] of moves.entries()) {
      const entry = byKey.get(change.key);
      if (!entry) continue;
      byKey.delete(change.key);
      first ??= change;
      block.push({ ...entry, group });
      const next = moves[index + 1];
      if (next && next.after === change.key && change.before === next.key && byKey.has(next.key)) continue;
      const before = target.findIndex(e => entryKey(e) === change.before);
      const after = target.findIndex(e => entryKey(e) === first?.after);
      const preferred = before >= 0 ? before : after >= 0 ? after + 1 : first.index;
      const start = Math.max(floor, Math.min(preferred, target.length));
      target.splice(start, 0, ...block);
      floor = start + block.length;
      block = [];
      first = undefined;
    }
  }
  return groups.sidebar.concat(groups.more);
}

export function move(visible: Entry[], preferences: Move[], key: string, group: Group, index: number): Move[] {
  // Re-anchor every already moved row against its new neighbors. Recording just
  // the latest drop breaks chained moves when a previous anchor also moves.
  const visibleKeys = new Set(visible.map(entryKey));
  const changes = preferences.filter(item => !visibleKeys.has(item.key));
  const moved = new Set([...preferences.map(item => item.key), key]);
  for (const section of ['sidebar', 'more'] as const) {
    const keys = visible.filter(entry => entry.group === section && entryKey(entry) !== key).map(entryKey);
    if (section === group) keys.splice(index, 0, key);
    keys.forEach((id, position) => {
      if (moved.has(id)) changes.push({
        key: id, group: section, index: position, before: keys[position + 1], after: keys[position - 1],
      });
    });
  }
  return changes;
}

/** Map a displayed drop gap to the authorized layout, even when a module is not rendered. */
export function moveVisible(all: Entry[], visible: Entry[], changes: Move[], key: string, group: Group, index: number) {
  if ((group !== 'sidebar' && group !== 'more') || !visible.some(row => entryKey(row) === key)) return;
  const peers = visible.filter(row => row.group === group && entryKey(row) !== key);
  if (!Number.isSafeInteger(index) || index < 0 || index > peers.length) return;
  const anchor = peers[index];
  const groupRows = all.filter(row => row.group === group && entryKey(row) !== key);
  const position = anchor ? groupRows.findIndex(row => entryKey(row) === entryKey(anchor)) : groupRows.length;
  if (position >= 0) return move(all, changes, key, group, position);
}
