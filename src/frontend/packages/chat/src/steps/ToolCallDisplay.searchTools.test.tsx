/**
 * F006 AC-39: the `search_tools` step finds tools; it is a tool step, not a web search card.
 */
import { cleanup, screen } from '@testing-library/react';
import { renderInHost } from './testHost';
import type { AgentToolCall } from './types';
import { ToolCallDisplay } from './ToolCallDisplay';
import { afterEach, expect, it } from 'vitest';

afterEach(cleanup);


it('shows search_tools as a tool step named "Find tools"', () => {
    const call: AgentToolCall = {
        tool_call_id: 't1', tool_name: 'search_tools', tool_type: 'tool', inflight: false,
        results: 'Loaded: company_info', params: { query: 'company', top_k: 5 },
    } as AgentToolCall;
    renderInHost(<ToolCallDisplay toolCall={call} />);
    expect(screen.getByText('shared:run_steps.state_tool_done')).toBeTruthy();
    expect(screen.queryByText('shared:run_steps.state_web_search_done')).toBeNull();
});
