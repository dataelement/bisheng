/**
 * F002 AC-05: the knowledge tool's first result item is a search summary, not a
 * knowledge base; the result card must not show it as a chip.
 */
import { normaliseKnowledgeResults } from './ToolCallDisplay';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/components/ChatErrorCard', () => ({ ChatErrorCard: () => null }));
jest.mock('~/components/Memory/MemorySearchHits', () => ({ MemorySearchHits: () => null }));

const localize = ((key: string) => key) as Parameters<typeof normaliseKnowledgeResults>[1];
const chunk = (id: string, name: string) =>
    `{<knowledge_base_id>${id}</knowledge_base_id>\n<knowledge_base_name>${name}</knowledge_base_name>\n<file_title>a.pdf</file_title>}`;

it('ignores the retrieval summary item', () => {
    const items = [
        { retrieval_summary: { matched: 30, returned: 2, reranked: false, notes: [] } },
        chunk('7', 'Policies'),
        chunk('8', 'Finance'),
    ];
    expect(normaliseKnowledgeResults(items, localize).map((kb) => kb.name)).toEqual(['Policies', 'Finance']);
});

it('keeps the same chips as before for results without a summary', () => {
    const items = [chunk('7', 'Policies'), chunk('7', 'Policies')];
    expect(normaliseKnowledgeResults(items, localize)).toHaveLength(1);
});
