import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { getAssistantRuntimeSkills } from '@/controllers/API/assistantRuntime';
import Parameter from './Parameter';

vi.mock('@/controllers/API/assistantRuntime', () => ({
    assistantRuntimeSkillsQueryKey: ['assistant-runtime-skills'],
    getAssistantRuntimeSkills: vi.fn(),
}));
vi.mock('@/controllers/request', () => ({ default: {}, showApiError: vi.fn() }));

it('updates the real node parameter immediately when a skill is selected or removed', async () => {
    vi.mocked(getAssistantRuntimeSkills).mockResolvedValue({ candidates: [{ skill_id: 1, name: 'Report skill', kind: 'tenant', status: 'enabled' }], selected: [] });
    const item = { type: 'assistant_skills', key: 'skill_bindings', value: [] };
    function Node() {
        const [, refresh] = useState(0);
        return <Parameter node={{ id: 'agent-1', type: 'agent', v: 3 } as never} nodeId="agent-1" item={item as never}
            onFouceUpdate={() => refresh(value => value + 1)} onAddSysPrompt={vi.fn()} onVarEvent={vi.fn()} onStatusChange={vi.fn()} onOutPutChange={vi.fn()} />;
    }
    const query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={query}><MemoryRouter initialEntries={['/flow/wf']}><Routes><Route path="/flow/:id" element={<Node />} /></Routes></MemoryRouter></QueryClientProvider>);
    fireEvent.click(screen.getByRole('combobox'));
    const option = await screen.findByRole('option', { name: /Report skill/ });
    fireEvent.click(option);
    await waitFor(() => expect(option).toHaveAttribute('aria-selected', 'true'));
    expect(item.value).toHaveLength(1);
    fireEvent.click(option);
    await waitFor(() => expect(option).toHaveAttribute('aria-selected', 'false'));
    expect(item.value).toEqual([]);
});

it.each([
    { type: 'agent', value: [], label: 'output', files: true },
    { type: 'agent', value: [{ key: 'result', label: 'Result' }], label: 'Result', files: true },
    { type: 'llm', value: [{ key: 'result', label: 'Result' }], label: 'Result', files: false },
])('shows generated file outputs only for $type ($label)', ({ type, value, label, files }) => {
    const item = { type: 'var', key: 'output', value };
    render(<Parameter node={{ id: 'node', type, v: 3 } as never} nodeId="node" item={item as never}
        onFouceUpdate={vi.fn()} onAddSysPrompt={vi.fn()} onVarEvent={vi.fn()} onStatusChange={vi.fn()} onOutPutChange={vi.fn()} />);
    expect(screen.getByText(label)).toBeVisible();
    expect(Boolean(screen.queryByText(label + '_deliverables'))).toBe(files);
    expect(item.value).toBe(value);
});
