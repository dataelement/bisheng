import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { Dialog } from '@/components/bs-ui/dialog';
import AutoPromptDialog from './AutoPromptDialog';
import { getAssistantOptimizeTaskApi } from '@/controllers/API/assistant';
import { showApiError } from '@/controllers/request';

vi.mock('@/store/assistantStore', () => ({ useAssistantStore: () => ({ assistantState: { prompt: 'Prompt' }, dispatchAssistant: vi.fn() }) }));
vi.mock('@/controllers/API/assistant', () => ({ getAssistantOptimizeTaskApi: vi.fn().mockResolvedValue({ task_id: 'task' }) }));
vi.mock('@/controllers/request', () => ({ managementStreamUrl: (url: string) => url, showApiError: vi.fn() }));
vi.mock('@/components/bs-comp/cardComponent', () => ({ TitleIconBg: () => null }));
vi.mock('i18next', () => ({ t: (key: string) => key }));
class Stream {
    static opened: Stream[] = [];
    onmessage: ((event: { data: string }) => void) | null = null;
    onerror: (() => void) | null = null;
    close = vi.fn();
    constructor() { Stream.opened.push(this); }
    send(type: string, message: unknown) { act(() => this.onmessage?.({ data: JSON.stringify({ type, message }) })); }
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); Stream.opened = []; });
it('replaces opening remarks and dependent results when retrying optimization', async () => {
    vi.stubGlobal('EventSource', Stream);
    render(<MemoryRouter><Dialog open><AutoPromptDialog onOpenChange={vi.fn()} /></Dialog></MemoryRouter>);
    await waitFor(() => expect(Stream.opened).toHaveLength(1));
    const first = Stream.opened[0];
    first.send('guide_word', 'First opening');
    first.send('guide_question', ['Old question']);
    first.send('tool_list', [{ id: 1, name: 'Old tool' }]);
    first.send('end', 'Optimization failed');
    fireEvent.click(screen.getByRole('button', { name: 'build.retry' }));
    await waitFor(() => expect(Stream.opened).toHaveLength(2));
    expect(first.close).toHaveBeenCalled();
    expect(screen.queryByText('Old question')).toBeNull();
    expect(screen.queryByText('Old tool')).toBeNull();
    first.send('guide_word', 'Stale result');
    Stream.opened[1].send('guide_word', 'Second opening');
    expect(screen.getAllByRole('textbox')[1]).toHaveValue('Second opening');
});
it('unlocks retry when task creation fails', async () => {
    vi.stubGlobal('EventSource', Stream);
    const error = new Error('Task unavailable');
    vi.mocked(getAssistantOptimizeTaskApi).mockRejectedValueOnce(error);
    render(<MemoryRouter><Dialog open><AutoPromptDialog onOpenChange={vi.fn()} /></Dialog></MemoryRouter>);
    await waitFor(() => expect(showApiError).toHaveBeenCalledWith(error));
    expect(screen.getByRole('button', { name: 'build.retry' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'build.retry' }));
    await waitFor(() => expect(Stream.opened).toHaveLength(1));
});
