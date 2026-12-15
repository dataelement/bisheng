import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SkillBinding } from '@/controllers/API/assistantRuntime';
import { getAssistantRuntimeModels, getAssistantRuntimeSkills } from '@/controllers/API/assistantRuntime';
import { AssistantModelSelect } from './AssistantModelSelect';
import { AssistantSkillSelect } from './AssistantSkillSelect';

vi.mock('@/controllers/API/assistantRuntime', () => ({
    getAssistantRuntimeModels: vi.fn(), getAssistantRuntimeSkills: vi.fn(),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

function mount(element: React.ReactNode) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(<QueryClientProvider client={client}>{element}</QueryClientProvider>);
}

const scope = { assistant_id: 'app-1' };
beforeEach(() => vi.resetAllMocks());

describe('assistant model choices', () => {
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
        await screen.findByRole('option', { name: 'First model' });
        expect(screen.queryByRole('option', { name: 'Invalid' })).toBeNull();
        expect(screen.getByRole('option', { name: 'Shared model' })).toHaveAttribute('aria-disabled', 'true');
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
        fireEvent.click(screen.getByRole('option', { name: /#9/ }));
        await waitFor(() => expect(screen.queryByRole('option', { name: /#9/ })).toBeNull());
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
        expect(screen.getByRole('option', { name: /Weekly report/ })).toHaveAttribute('aria-selected', 'true');
        fireEvent.change(trigger, { target: { value: 'Weekly' } });

        fireEvent.pointerDown(screen.getByText(target));
        expect(trigger).toHaveAttribute('aria-expanded', 'false');
        expect(trigger).toHaveValue('');
        expect(screen.queryByRole('listbox')).not.toBeInTheDocument();

        fireEvent.click(trigger);
        expect(screen.getByRole('option', { name: /Weekly report/ })).toHaveAttribute('aria-selected', 'true');
        fireEvent.keyDown(trigger, { key: 'Escape' });
        expect(trigger).toHaveAttribute('aria-expanded', 'false');
    });
});
