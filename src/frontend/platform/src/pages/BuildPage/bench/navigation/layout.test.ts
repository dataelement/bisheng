import { describe, expect, it } from 'vitest'
import { defaults, move, serialized, type Entry } from './layout'

const row = (id: string, group: Entry['group'] = 'sidebar'): Entry => ({ id, kind: 'builtin', label: '', icon: '', group })
const app: Entry = { ...row('x', 'hidden'), kind: 'hosted', name: 'Test', online: true }
const entries = [row('apps'), row('knowledge_space'), row('subscription'), row('square', 'more'), row('capabilities', 'more'), app]
describe('enterprise layout', () => {
  it('moves to an empty group, supports both directions, and never mutates a published layout', () => {
    const first = move(entries, entries[0], 'more', entries[4])
    expect(first.filter(e => e.group === 'more').map(e => e.id)).toEqual(['square','apps','capabilities'])
    expect(entries[0].group).toBe('sidebar')
    expect(move(first, app, 'sidebar', first[0])[0].id).toBe('x')
    expect(move(entries.slice(0, 3), entries[0], 'hidden').at(-1)?.group).toBe('hidden')
  })
  it('moves below the next row or after the last row', () => {
    const moved = move(entries, entries[0], 'sidebar', entries[1], true)
    expect(moved.slice(0, 3).map(r => r.id)).toEqual(['knowledge_space', 'apps', 'subscription'])
    expect(move(entries, entries[0], 'more', entries[4], true).filter(r => r.group === 'more').at(-1)?.id).toBe('apps')
  })
  it('restores only builtins and strips read-only properties on save', () => {
    expect(defaults(entries).filter(x => x.kind !== 'builtin')).toEqual([app])
    expect(serialized(app)).toEqual({ id: 'x', kind: 'hosted', label: '', icon: '', group: 'hidden' })
  })
})
