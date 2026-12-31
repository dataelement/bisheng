import { applyLayout, entryKey, move, moveVisible, parseLayout, type Entry } from './layout';

const item = (id: string, group: Entry['group'] = 'sidebar'): Entry =>
  ({ kind: 'builtin', id, group, access: 'granted', label: id, icon: '' });
const list = [item('apps'), item('subscription'), item('square', 'more')];

test('keeps moved identities only, retains updated metadata, and never revives hidden entries', () => {
  const changes = move(list, [], 'builtin:apps', 'more', 0);
  expect(changes).toHaveLength(1);
  expect(applyLayout(list.slice(1), changes)).toEqual(list.slice(1));
  const revised = [{ ...list[0], label: 'new', access: 'apply' as const }, list[1], list[2]];
  expect(applyLayout(revised, parseLayout(JSON.stringify(changes)))).toEqual([
    list[1], { ...revised[0], group: 'more' }, list[2],
  ]);
});
test('preserves relative order with new defaults and missing anchors', () => {
  const changes = move(list, [], 'builtin:square', 'sidebar', 1);
  const first = item('knowledge_space');
  expect(applyLayout([first, ...list], changes).map(x => x.id)).toEqual(['knowledge_space', 'apps', 'square', 'subscription']);
  expect(applyLayout([list[2]], changes)).toEqual([item('square')]);
  expect(applyLayout(list, move(applyLayout(list, changes), changes, 'builtin:apps', 'sidebar', 2)).map(x => x.id))
    .toEqual(['square', 'subscription', 'apps']);
});
test('corrupt local storage cannot inject a route, add items or merge application types', () => {
  const changed = move(list, [], 'builtin:apps', 'more', 1);
  const external = { ...list[0], kind: 'external' as const };
  expect(applyLayout([external], changed)).toEqual([external]);
  expect(parseLayout('{')).toEqual([]);
  expect(parseLayout('[null,{"key":"id","group":"hidden","index":2}]')).toEqual([]);
});

test('moving neighboring rows repeatedly never replays obsolete position anchors', () => {
  const initial = [item('a'), item('b'), item('c'), item('d', 'more')];
  let visible = initial;
  let changes: ReturnType<typeof move> = [];
  for (const [id, index, result] of [['b', 0, 'acbd'], ['c', 1, 'abcd'], ['a', 1, 'bacd'], ['b', 3, 'acdb'], ['c', 0, 'cadb']] as const) {
    changes = move(visible, changes, 'builtin:' + id, 'more', index);
    visible = applyLayout(initial, changes);
    expect(visible.map(entry => entry.id).join('')).toBe(result);
  }
});

test('regroups the old checklist by membership and persists a drop across the divider', () => {
  const old = parseLayout(JSON.stringify([{ key: 'builtin:square', group: 'more', index: 0, list: { index: 0 } }]));
  const original = applyLayout(list, old);
  expect(original).toEqual(list);
  const changed = move(original, old, 'builtin:square', 'sidebar', 1);
  const visible = applyLayout(list, parseLayout(JSON.stringify(changed)));
  expect(visible.map(row => row.id)).toEqual(['apps', 'square', 'subscription']);
  expect(visible.every(row => row.group === 'sidebar')).toBe(true);
  expect(applyLayout(list, move(visible, changed, 'builtin:square', 'more', 0))).toEqual(list);
});

test('a web or desktop drop uses visible neighbors and refuses stale or invalid positions', () => {
  const all = [item('hidden-module'), ...list];
  const next = moveVisible(all, list, [], 'builtin:square', 'sidebar', 1);
  expect(applyLayout(all, next ?? []).map(entry => entry.id)).toEqual(['hidden-module', 'apps', 'square', 'subscription']);
  expect(moveVisible(all, list, [], 'builtin:hidden-module', 'more', 0)).toBeUndefined();
  expect(moveVisible(all, list, [], 'builtin:apps', 'more', 2)).toBeUndefined();
  expect(moveVisible(all, list, [], 'builtin:square', 'sidebar', -1)).toBeUndefined();
});

test('keeps neighboring personal moves together when a publish reverses both anchors', () => {
  const a = item('knowledge_space'), b = item('apps');
  const x = item('capabilities', 'more'), y = item('square', 'more');
  const initial = [a, b, x, y];
  const one = move(initial, [], entryKey(x), 'sidebar', 1);
  const prefs = move(applyLayout(initial, one), one, entryKey(y), 'sidebar', 2);
  const ids = (entries: Entry[]) => applyLayout(entries, prefs).map(row => row.id);
  expect(ids([b, a, x, y])).toEqual([x.id, y.id, b.id, a.id]);
  expect(ids([a, item('news'), b, x, y])).toEqual([a.id, 'news', x.id, y.id, b.id]);
  expect(ids([a, x, y])).toEqual([a.id, x.id, y.id]);
  expect(ids([b, a, y])).toEqual([y.id, b.id, a.id]);
  expect(ids(initial)).toEqual([a.id, x.id, y.id, b.id]);
});

test('keeps the relative order of separated personal moves even if defaults cross', () => {
  const initial = ['a', 'b', 'c', 'x', 'y'].map(id => item(id));
  const one = move(initial, [], 'builtin:x', 'sidebar', 1);
  const prefs = move(applyLayout(initial, one), one, 'builtin:y', 'sidebar', 3);
  const published = [...initial].reverse();
  const ids = applyLayout(published, prefs).map(row => row.id);
  expect(ids.filter(id => ['x', 'y'].includes(id))).toEqual(['x', 'y']);
  expect(ids.filter(id => !['x', 'y'].includes(id))).toEqual(['c', 'b', 'a']);
});
