import { configuredKnowledgeDefaults, splitComposerKnowledge } from './composerKnowledge';

const space = (id: string) => ({ id, name: `kb ${id}`, type: 'space' });

it('keeps every selection visible when nothing is hidden', () => {
    const selected = [space('1'), space('2')];

    expect(splitComposerKnowledge(selected, [{ id: 1, name: 'A' }, { id: 2, name: 'B', show_in_composer: true }])).toEqual({
        visible: selected,
        hidden: [],
    });
    expect(splitComposerKnowledge(selected, undefined).hidden).toEqual([]);
});

it('moves configured knowledge bases hidden from the composer out of the tags', () => {
    const selected = [space('1'), space('2'), space('3')];

    const { visible, hidden } = splitComposerKnowledge(selected, [{ id: 2, name: 'B', show_in_composer: false }]);

    expect(visible.map((kb) => kb.id)).toEqual(['1', '3']);
    expect(hidden.map((kb) => kb.id)).toEqual(['2']);
});

it('compares ids as strings', () => {
    const { visible, hidden } = splitComposerKnowledge([space('2')], [{ id: 2, name: 'B', show_in_composer: false }]);

    expect(visible).toEqual([]);
    expect(hidden).toEqual([space('2')]);
});

it('preselects every configured knowledge base, shown or not', () => {
    const config = { orgKbs: [{ id: 1, name: 'A' }, { id: 2, name: 'B', show_in_composer: false }] };

    expect(configuredKnowledgeDefaults(config)).toEqual([
        { id: '1', name: 'A', type: 'space' },
        { id: '2', name: 'B', type: 'space' },
    ]);
    expect(configuredKnowledgeDefaults({ ...config, knowledgeBase: { enabled: false } })).toEqual([]);
    expect(configuredKnowledgeDefaults(undefined)).toEqual([]);
});
