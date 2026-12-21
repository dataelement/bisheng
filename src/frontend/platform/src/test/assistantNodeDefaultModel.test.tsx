import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { getAssistantRuntimeModels } from '@/controllers/API/assistantRuntime';
import Parameter from '@/pages/BuildPage/flow/FlowNode/Parameter';
import type { WorkflowNode, WorkflowNodeParam } from '@/types/flow';

vi.mock('@/controllers/API/assistantRuntime', () => ({
    getAssistantRuntimeModels: vi.fn(), getAssistantRuntimeSkills: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

function mount(value: string) {
    const item: WorkflowNodeParam = { key: 'model_id', type: 'agent_model', value };
    const node: WorkflowNode = {
        id: 'agent_1', name: 'Assistant', description: '', type: 'agent',
        group_params: [{ params: [item] }],
    };
    const onStatusChange = vi.fn();
    function Editor() {
        const [, forceUpdate] = useState(0);
        return <Parameter node={node} nodeId={node.id} item={item}
            onFouceUpdate={() => forceUpdate(count => count + 1)}
            onStatusChange={onStatusChange} onOutPutChange={vi.fn()}
            onVarEvent={vi.fn()} onAddSysPrompt={vi.fn()} />;
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/flow/workflow_1']}>
            <Routes><Route path="/flow/:id" element={<Editor />} /></Routes>
        </MemoryRouter>
    </QueryClientProvider>);
    return { item, onStatusChange };
}

beforeEach(() => vi.resetAllMocks());

describe('assistant node model parameter', () => {
    it('shows and validates the first candidate immediately, before saving the workflow', async () => {
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({
            candidates: [{ id: '3', name: 'First model' }, { id: '5', name: 'Second model' }], current: null,
        });
        const { item, onStatusChange } = mount('');
        await waitFor(() => expect(item.value).toBe('3'));
        expect(screen.getByRole('combobox')).toHaveTextContent('First model');
        const registration = onStatusChange.mock.lastCall?.[1] as { validate: () => false | string };
        expect(registration.validate()).toBe(false);
    });

    it('keeps the existing shared model when the editor cannot select it', async () => {
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({
            candidates: [{ id: '3', name: 'First model' }],
            current: { id: '6', name: 'Shared model', valid: true, visible: false, online: true },
        });
        const { item } = mount('6');
        await screen.findByText('Shared model');
        expect(item.value).toBe('6');
    });

    it('leaves the parameter empty when no model is selectable', async () => {
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({ candidates: [], current: null });
        const { item } = mount('');
        await waitFor(() => expect(getAssistantRuntimeModels).toHaveBeenCalled());
        expect(item.value).toBe('');
        expect(screen.getByRole('combobox')).toHaveTextContent('build.selectModel');
    });
});
