import { knowledgeHits } from '../knowledgeHits';

const chunk = (title: string) => `{<file_title>${title}</file_title>\\n<paragraph_content>body</paragraph_content>}`;

it('prefers extra_info.hits from the backend', () => {
    const step = { output: chunk('before-cut.pdf'), extraInfo: { hits: ['policy-a.pdf', 'policy-b.docx'] } };
    expect(knowledgeHits(step)).toEqual([{ title: 'policy-a.pdf' }, { title: 'policy-b.docx' }]);
});

it('reads file titles from a cut search_knowledge_base output', () => {
    // eslint-disable-next-line no-restricted-syntax -- payload keys of search_knowledge_base, not UI copy
    const full = JSON.stringify({ 状态: '成功', 结果: [chunk('policy-a.pdf'), chunk('policy-a.pdf'), chunk('policy-b.docx')] });
    const cut = `${full.slice(0, full.lastIndexOf('<paragraph_content>'))}…`;
    expect(knowledgeHits({ output: cut, extraInfo: {} })).toEqual([{ title: 'policy-a.pdf' }, { title: 'policy-b.docx' }]);
});

it('keeps the array-of-objects shape', () => {
    const output = JSON.stringify([{ title: 'A' }, { file_name: 'B' }, { name: 'C' }]);
    expect(knowledgeHits({ output, extraInfo: {} }).map((h) => h.title)).toEqual(['A', 'B', 'C']);
});

it('finds no hit in plain text', () => {
    expect(knowledgeHits({ output: 'no related knowledge found', extraInfo: {} })).toEqual([]);
});
