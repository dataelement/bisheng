import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { saveAssistanttApi } from '@/controllers/API/assistant';
import { useAssistantStore } from '@/store/assistantStore';
import EditAssistant from '../index';

const detail = { id: 'a', name: 'A', desc: '', status: 1, prompt: '', guide_word: '', guide_question: [], model_name: '1', max_token: 1, tool_list: [], flow_list: [], knowledge_list: [] };

vi.mock('@/controllers/API/assistant', () => ({ getAssistantDetailApi: vi.fn(async () => ({ ...detail })), saveAssistanttApi: vi.fn(), changeAssistantStatusApi: vi.fn() }));
vi.mock('@/controllers/API/flow', () => ({ checkAppEditPermission: vi.fn(async () => true) }));
vi.mock('@/controllers/request', () => ({ handleUiRequest: (run: (...args: unknown[]) => Promise<unknown>) => (...args: unknown[]) => { void Promise.resolve().then(() => run(...args)).catch(() => undefined); }, showApiError: vi.fn() }));
vi.mock('@/components/bs-comp/permission/useResourceActions', () => ({ useResourceActions: () => ({ actions: {} }), hasResourceAction: () => true }));
vi.mock('@/components/bs-comp/apiComponent', () => ({ default: () => null }));
vi.mock('../useAutoDescription', () => ({ useAutoDescription: () => undefined }));
vi.mock('../Header', () => ({ default: () => null }));
vi.mock('../Prompt', () => ({ default: () => null }));
vi.mock('../Setting', () => ({ default: () => null }));
vi.mock('../TestChat', () => ({
    default: ({ outdated, onApply, onClear }: { outdated: boolean; onApply: () => void; onClear: () => void }) => <div>
        <textarea id="bs-send-input" aria-label="composer" onFocus={() => { if (outdated) onApply(); }} />
        <button onClick={onClear}>clear</button>
        <output>{String(outdated)}</output>
    </div>,
}));

const open = async () => {
    render(<RouterProvider router={createMemoryRouter([{ path: '/assistant/:id', element: <EditAssistant /> }], { initialEntries: ['/assistant/a'] })} />);
    const composer = await screen.findByLabelText('composer');
    act(() => useAssistantStore.getState().dispatchAssistant('setting', { temperature: 1 }));
    await waitFor(() => expect(screen.getByText('true')).toBeInTheDocument());
    return composer;
};
const settle = async () => { for (let i = 0; i < 5; i += 1) await act(() => new Promise<void>(resolve => { setTimeout(resolve, 10); })); };

beforeEach(() => vi.mocked(saveAssistanttApi).mockReset());
afterEach(cleanup);

it('AC-04: a rejected save is tried once and keeps the chat, the draft and the unsaved state', async () => {
    vi.mocked(saveAssistanttApi).mockResolvedValue(null as never);
    const composer = await open();
    fireEvent.change(composer, { target: { value: 'draft' } });
    act(() => composer.focus());
    await settle();
    expect(saveAssistanttApi).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText('composer')).toBe(composer);
    expect(composer).toHaveValue('draft');
    expect(screen.getByText('true')).toBeInTheDocument();
});

it('AC-04: an accepted save restarts the chat and returns the caret and the draft', async () => {
    vi.mocked(saveAssistanttApi).mockResolvedValue(true as never);
    const composer = await open();
    fireEvent.change(composer, { target: { value: 'draft' } });
    act(() => composer.focus());
    await settle();
    const restarted = screen.getByLabelText('composer');
    expect(restarted).not.toBe(composer);
    expect(restarted).toHaveFocus();
    expect(restarted).toHaveValue('draft');
    expect(saveAssistanttApi).toHaveBeenCalledTimes(1);
});

it('AC-04: clearing the chat does not pretend the changes were saved', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'clear' }));
    await settle();
    expect(screen.getByText('true')).toBeInTheDocument();
    expect(saveAssistanttApi).not.toHaveBeenCalled();
});
