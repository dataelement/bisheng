/**
 * F002 AC-05: the knowledge tool's first result item is a search summary, not a
 * knowledge base; the result card must not show it as a chip.
 */
/* eslint-disable no-restricted-syntax -- knowledge-base names are fixture data, not UI copy */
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
        chunk('7', '制度库'),
        chunk('8', '财务库'),
    ];
    expect(normaliseKnowledgeResults(items, localize).map((kb) => kb.name)).toEqual(['制度库', '财务库']);
});

it('keeps the same chips as before for results without a summary', () => {
    const items = [chunk('7', '制度库'), chunk('7', '制度库')];
    expect(normaliseKnowledgeResults(items, localize)).toHaveLength(1);
});
