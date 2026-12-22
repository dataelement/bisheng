import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SkillBinding } from '@/controllers/API/assistantRuntime';
import { getAssistantRuntimeModels, getAssistantRuntimeSkills } from '@/controllers/API/assistantRuntime';
import { AssistantModelSelect } from './AssistantModelSelect';
import { AssistantSkillSelect } from './AssistantSkillSelect';

vi.mock('@/controllers/API/assistantRuntime', () => ({
    assistantRuntimeSkillsQueryKey: ['assistant-runtime-skills'],
    getAssistantRuntimeModels: vi.fn(), getAssistantRuntimeSkills: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));

function mount(element: React.ReactNode) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(<QueryClientProvider client={client}>{element}</QueryClientProvider>);
}

const scope = { assistant_id: 'app-1' };
beforeEach(() => vi.resetAllMocks());

describe('assistant model choices', () => {
    it('chooses a provider before a model and searches the provider/model path', async () => {
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({ candidates: [
            { id: '1', name: 'Model A', provider_id: 'a', provider_name: 'Provider A' },
            { id: '2', name: 'Model B', provider_id: 'b', provider_name: 'Provider B' },
        ], current: null });
        const onChange = vi.fn();
        mount(<AssistantModelSelect scope={scope} value={null} onChange={onChange} />);
        fireEvent.click(screen.getByRole('combobox'));
        fireEvent.click(await screen.findByRole('treeitem', { name: 'Provider B' }));
        expect(onChange).not.toHaveBeenCalled();
        fireEvent.click(await screen.findByRole('treeitem', { name: 'Model B' }));
        expect(onChange).toHaveBeenCalledWith('2');
        fireEvent.click(screen.getByRole('combobox'));
        fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Provider A' } });
        expect(await screen.findByText(/Provider A.*Model A/)).toBeInTheDocument();
    });
    it('retains a legitimate hidden selection without changing it or offering it as a new choice', async () => {
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({
            candidates: [{ id: '1', name: 'First model' }, { id: '', name: 'Invalid' }],
            current: { id: '3', name: 'Shared model', valid: true, visible: false, online: true },
        });
        const onChange = vi.fn();
        mount(<AssistantModelSelect scope={scope} value="3" onChange={onChange} />);
        await screen.findByText('Shared model');
        expect(screen.queryByText(/unavailable/)).toBeNull();
        expect(onChange).not.toHaveBeenCalled();
        fireEvent.click(screen.getByRole('combobox'));
        await screen.findByRole('treeitem', { name: 'Shared model' });
        expect(screen.getByRole('treeitem', { name: 'Shared model' })).toHaveAttribute('aria-disabled', 'true');
        fireEvent.click(screen.getByRole('treeitem', { name: 'assistantRuntime.unknownProvider' }));
        await screen.findByRole('treeitem', { name: 'First model' });
        expect(screen.queryByRole('option', { name: 'Invalid' })).toBeNull();
    });

    it('defaults an empty new node to the first candidate, and leaves empty catalogs empty', async () => {
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({ candidates: [{ id: '2', name: 'Ordered first' }, { id: '1', name: 'Second' }], current: null });
        const onChange = vi.fn();
        const view = mount(<AssistantModelSelect scope={scope} value="" defaultFirst onChange={onChange} />);
        await waitFor(() => expect(onChange).toHaveBeenCalledWith('2'));
        view.unmount();
        vi.mocked(getAssistantRuntimeModels).mockResolvedValue({ candidates: [], current: null });
        onChange.mockClear();
        mount(<AssistantModelSelect scope={scope} value="" defaultFirst onChange={onChange} />);
        await waitFor(() => expect(getAssistantRuntimeModels).toHaveBeenCalledTimes(2));
        expect(onChange).not.toHaveBeenCalled();
    });
});

describe('assistant skill choices', () => {
    it('retains and allows removing configured skills when the candidate service fails', async () => {
        vi.mocked(getAssistantRuntimeSkills).mockRejectedValue(new Error('unavailable'));
        const onChange = vi.fn();
        mount(<AssistantSkillSelect scope={scope} value={[{ skill_id: 9, name: 'Configured', kind: 'personal', status: 'enabled' }]} onChange={onChange} />);
        await screen.findByText('assistantRuntime.skillLoadFailed');
        expect(onChange).not.toHaveBeenCalled();
        expect(screen.getByRole('combobox')).toBeDisabled();
        fireEvent.click(screen.getByRole('button', { name: 'sharedUi.remove' }));
        expect(onChange).toHaveBeenCalledWith([]);
    });
    it('keeps same-name IDs separate and permits removal of another editor’s personal binding', async () => {
        const hidden: SkillBinding = { skill_id: 9, name: 'report', kind: 'personal', owner_user_id: 101, status: 'enabled' };
        vi.mocked(getAssistantRuntimeSkills).mockResolvedValue({ candidates: [{ ...hidden, skill_id: 1, kind: 'tenant' }, { ...hidden, skill_id: 2, owner_user_id: 102 }], selected: [hidden] });
        function Editor() {
            const [value, setValue] = useState([hidden]);
            return <AssistantSkillSelect scope={scope} value={value} onChange={setValue} />;
        }
        mount(<Editor />);
        await screen.findAllByText(/#9/);
        fireEvent.click(screen.getByRole('combobox'));
        expect(await screen.findByRole('option', { name: /#1/ })).toBeInTheDocument();
        expect(screen.getByRole('option', { name: /#2/ })).toBeInTheDocument();
        // A retained personal grant can be removed but cannot be selected again.
        expect(screen.queryByRole('option', { name: /#9/ })).toBeNull();
        expect(screen.getByText('assistantRuntime.retainedSkills')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'sharedUi.remove' }));
        await waitFor(() => expect(screen.queryByText(/#9/)).toBeNull());
    });

    it('refreshes on open and removes deleted personal and shared skills from the dropdown', async () => {
        const picks: SkillBinding[] = [
            { skill_id: 3, name: 'Personal', kind: 'personal', status: 'enabled' },
            { skill_id: 4, name: 'Shared', kind: 'tenant', status: 'enabled' },
        ];
        const live: SkillBinding = { skill_id: 5, name: 'Current', kind: 'tenant', status: 'enabled' };
        vi.mocked(getAssistantRuntimeSkills).mockResolvedValueOnce({ candidates: [...picks, live], selected: picks });
        const onChange = vi.fn();
        mount(<AssistantSkillSelect scope={scope} value={picks} onChange={onChange} />);
        await screen.findByText(/Personal.*#3/);
        vi.mocked(getAssistantRuntimeSkills).mockResolvedValue({
            candidates: [live], selected: picks.map(skill => ({ ...skill, status: 'deleted' })),
        });
        fireEvent.click(screen.getByRole('combobox'));
        expect(await screen.findByRole('option', { name: /Current.*#5/ })).toBeInTheDocument();
        expect(screen.queryByRole('option', { name: /#3|#4/ })).toBeNull();
        expect(screen.getByText(/Personal.*references.unavailable/)).toBeInTheDocument();
        expect(screen.getByText(/Shared.*references.unavailable/)).toBeInTheDocument();
        expect(onChange).not.toHaveBeenCalled();
    });

    it.each(['Node tools', 'Canvas'])('dismisses the workflow panel when %s consumes the outside pointer event', async (target) => {
        const skill: SkillBinding = { skill_id: 1, name: 'Weekly report', kind: 'tenant', status: 'enabled' };
        vi.mocked(getAssistantRuntimeSkills).mockResolvedValue({ candidates: [skill], selected: [] });
        function Editor() {
            const [value, setValue] = useState<SkillBinding[]>([]);
            return <div className="react-flow">
                <AssistantSkillSelect scope={{ workflow_id: 'flow-1', node_id: 'agent-1' }} value={value} onChange={setValue} />
                <button onPointerDown={event => event.stopPropagation()}>Node tools</button>
                <div onPointerDown={event => event.stopPropagation()}>Canvas</div>
            </div>;
        }
        mount(<Editor />);
        const trigger = screen.getByRole('combobox');
        await waitFor(() => expect(trigger).not.toBeDisabled());
        fireEvent.click(trigger);
        fireEvent.click(await screen.findByRole('option', { name: /Weekly report/ }));
        expect(trigger).toHaveAttribute('aria-expanded', 'true');
        expect(await screen.findByRole('option', { name: /Weekly report/ })).toHaveAttribute('aria-selected', 'true');
        fireEvent.change(trigger, { target: { value: 'Weekly' } });

        fireEvent.pointerDown(screen.getByText(target));
        expect(trigger).toHaveAttribute('aria-expanded', 'false');
        expect(trigger).toHaveValue('');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

        fireEvent.click(trigger);
        expect(await screen.findByRole('option', { name: /Weekly report/ })).toHaveAttribute('aria-selected', 'true');
        fireEvent.keyDown(trigger, { key: 'Escape' });
        expect(trigger).toHaveAttribute('aria-expanded', 'false');
    });
});
