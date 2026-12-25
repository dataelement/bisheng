/**
 * F004 design §7 item 2: a tool call that was running when the user stopped
 * the run is shown as stopped, not as a failure.
 */
import { cleanup, screen } from '@testing-library/react';
import { renderInHost } from './testHost';
import type { AgentToolCall } from './types';
import { STOPPED_TOOL_NOTE } from "../core";
import { ToolCallDisplay } from './ToolCallDisplay';
import { afterEach, expect, it } from 'vitest';

afterEach(cleanup);


const call = (over: Partial<AgentToolCall> = {}): AgentToolCall => ({
    tool_call_id: 't1',
    tool_name: 'my_tool',
    tool_type: 'tool',
    inflight: false,
    ...over,
});

it('matches the note the backend stores', () => {
    expect(STOPPED_TOOL_NOTE).toBe('stopped by user');
});

it('shows a stopped call with the neutral label and no error text', () => {
    renderInHost(<ToolCallDisplay toolCall={call({ error: STOPPED_TOOL_NOTE })} />);
    expect(screen.getByText('shared:run_steps.tool_stopped')).toBeTruthy();
    expect(screen.getByTestId('tool-call-stopped')).toBeTruthy();
    expect(screen.queryByText('shared:run_steps.state_tool_failed')).toBeNull();
    expect(screen.queryByText(STOPPED_TOOL_NOTE)).toBeNull();
});

it.each(['knowledge', 'web'])('does the same for a %s call', (toolType) => {
    renderInHost(<ToolCallDisplay toolCall={call({ tool_type: toolType, error: STOPPED_TOOL_NOTE })} />);
    expect(screen.getByText('shared:run_steps.tool_stopped')).toBeTruthy();
    expect(screen.queryByText(STOPPED_TOOL_NOTE)).toBeNull();
});

it('keeps the failed style for a real tool error', () => {
    renderInHost(<ToolCallDisplay toolCall={call({ error: 'timeout' })} />);
    expect(screen.getByText('shared:run_steps.state_tool_failed')).toBeTruthy();
    expect(screen.getByText('timeout')).toBeTruthy();
    expect(screen.queryByTestId('tool-call-stopped')).toBeNull();
});
