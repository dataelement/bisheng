import { applyDefaultsOnce, applyToolDefaults, pruneToolSelection } from './agentToolDefaults';
import type { AvailableToolGroup } from './AgentToolSelector';

const web: AvailableToolGroup = { id: 1, name: 'Web', default_checked: true, children: [{ id: 11, tool_key: 'web_search' }] };
const code: AvailableToolGroup = { id: 2, name: 'Code', default_checked: true, children: [{ id: 21, tool_key: 'bisheng_code_interpreter' }] };
const time: AvailableToolGroup = { id: 3, name: 'Time', children: [{ id: 31, tool_key: 'time' }] };

describe('applyToolDefaults', () => {
    it('preselects every default for a new account', () => {
        const { selection, applied } = applyToolDefaults(undefined, undefined, [web, code, time]);
        expect(selection.map((g) => g.id)).toEqual([1, 2]);
        expect(selection.every((g) => !('auto' in g))).toBe(true);
        expect(applied.sort()).toEqual([1, 2]);
    });

    it('keeps a default the user turned off', () => {
        const { selection } = applyToolDefaults([], [1, 2], [web, code, time]);
        expect(selection).toEqual([]);
    });

    it('adds a group that became a default after the last visit', () => {
        const restored = [{ id: 3, name: 'Time', children: [] }];
        const { selection } = applyToolDefaults(restored, [1], [web, code, time]);
        expect(selection.map((g) => g.id)).toEqual([3, 2]);
    });

    it('keeps a legacy snapshot without an applied record as is', () => {
        const restored = [{ id: 1, name: 'Web', children: [] }, { id: 3, name: 'Time', children: [] }];
        const { selection, applied } = applyToolDefaults(restored, undefined, [web, code, time]);
        expect(selection.map((g) => g.id)).toEqual([1, 3]);
        expect(applied.sort()).toEqual([1, 2]);
    });

    it('skips a default whose tools are all disabled for the account', () => {
        const off = { ...code, children: [{ id: 21, tool_key: 'bisheng_code_interpreter', enabled: false }] };
        const { selection } = applyToolDefaults(undefined, undefined, [off]);
        expect(selection).toEqual([]);
    });
});

describe('applyDefaultsOnce', () => {
    it('preselects skill defaults once and keeps an unchecked default unchecked', () => {
        const first = applyDefaultsOnce<string, string>(undefined, undefined, ['brief'], (name) => name);
        expect(first.selection).toEqual(['brief']);
        const later = applyDefaultsOnce<string, string>([], first.applied, ['brief'], (name) => name);
        expect(later.selection).toEqual([]);
    });

    it('adds an item that became a default mid-session on the next catalog change', () => {
        const { selection, applied } = applyDefaultsOnce<string, string>(['notes'], ['brief'], ['brief', 'report'], (name) => name);
        expect(selection).toEqual(['notes', 'report']);
        expect(applied.sort()).toEqual(['brief', 'report']);
    });
});

describe('pruneToolSelection', () => {
    const selected = [
        { id: 1, name: 'Web', children: [{ id: 11, tool_key: 'web_search' }] },
        { id: 4, name: 'Company', children: [{ id: 41, tool_key: 'a' }, { id: 42, tool_key: 'b' }] },
    ];

    it('clears the selection when no tool is turned on', () => {
        expect(pruneToolSelection(selected, [])).toEqual([]);
    });

    it('drops closed groups and narrows a group to its turned-on tools', () => {
        const company = { id: 4, name: 'Company', children: [{ id: 41, tool_key: 'a' }] };
        expect(pruneToolSelection(selected, [company])).toEqual([
            { id: 4, name: 'Company', description: undefined, children: [{ id: 41, tool_key: 'a', name: undefined, desc: undefined }] },
        ]);
    });
});
