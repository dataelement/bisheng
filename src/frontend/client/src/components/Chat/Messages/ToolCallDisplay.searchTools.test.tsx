/**
 * F006 AC-39: the `search_tools` step finds tools; it is a tool step, not a web search card.
 */
import { render, screen } from '@testing-library/react';
import type { AgentToolCall } from '~/api/chatApi';
import ToolCallDisplay from './ToolCallDisplay';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/components/ChatErrorCard', () => ({ ChatErrorCard: () => null }));
jest.mock('~/components/Memory/MemorySearchHits', () => ({ MemorySearchHits: () => null }));

it('shows search_tools as a tool step named "Find tools"', () => {
    const call: AgentToolCall = {
        tool_call_id: 't1', tool_name: 'search_tools', tool_type: 'tool', inflight: false,
        results: 'Loaded: company_info', params: { query: 'company', top_k: 5 },
    } as AgentToolCall;
    render(<ToolCallDisplay toolCall={call} />);
    expect(screen.getByText('com_tools_state_tool_done')).toBeInTheDocument();
    expect(screen.queryByText('com_tools_state_web_search_done')).toBeNull();
});

it('shows list_knowledge_bases as a tool step, not as retrieved knowledge (F021 AC-17)', () => {
    const call: AgentToolCall = {
        tool_call_id: 't2', tool_name: 'list_knowledge_bases', tool_type: 'tool', inflight: false,
        results: '{"knowledge_bases": [{"id": "7", "name": "HR"}], "has_more": false}', params: { keyword: 'HR' },
    } as AgentToolCall;
    render(<ToolCallDisplay toolCall={call} />);
    expect(screen.getByText('com_tools_state_tool_done')).toBeInTheDocument();
    expect(screen.queryByText('com_tools_state_knowledge_done')).toBeNull();
});
