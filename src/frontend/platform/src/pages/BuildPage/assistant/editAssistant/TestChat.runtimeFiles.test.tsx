import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { createAssistantRuntimeContext, closeAssistantRuntimeContext, uploadAssistantRuntimeFile } from '@/controllers/API/assistantRuntime';
import { mcpActions } from '@/controllers/API/mcp';
import TestChat from './TestChat';
import type { ReactNode } from 'react';

const capture = vi.hoisted(() => ({ busy: false, beforeSend: null as null | (() => Promise<[Record<string, unknown>, string]>) }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
vi.mock('@/controllers/API/assistantRuntime', () => ({ createAssistantRuntimeContext: vi.fn(), closeAssistantRuntimeContext: vi.fn().mockResolvedValue({}), touchAssistantRuntimeContext: vi.fn().mockResolvedValue({}), uploadAssistantRuntimeFile: vi.fn() }));
vi.mock('@/controllers/API/mcp', () => ({ mcpActions: { list: vi.fn().mockResolvedValue([]) } }));
vi.mock('@/components/bs-comp/chatComponent', () => ({ default: (props: { onBeforSend: typeof capture.beforeSend; composerAttachments: { view: ReactNode; busy: boolean }; composerNotice: ReactNode }) => {
    capture.beforeSend = props.onBeforSend;
    capture.busy = props.composerAttachments.busy;
    return <>{props.composerNotice}{props.composerAttachments.view}</>;
} }));
vi.mock('@/components/bs-comp/chatComponent/messageStore', () => ({ useMessageStore: () => ({ messages: [], changeChatId: vi.fn(), inputLocked: false }) }));
vi.mock('@/components/bs-comp/cardComponent/avatar', () => ({ default: () => null }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

it('uploads into this debug window, sends its context, and closes it on unmount', async () => {
    vi.stubGlobal('localStorage', { getItem: vi.fn().mockReturnValue('') });
    vi.mocked(createAssistantRuntimeContext).mockResolvedValue({ context_id: 'window-1', expires_at: '' });
    vi.mocked(uploadAssistantRuntimeFile).mockResolvedValue({ file_id: 'file-1', file_name: 'report.txt', file_url: '/api/v1/assistant/runtime/files/file-1' });
    const view = render(<TestChat assisId="assistant-1" guideQuestion={[]} onClear={vi.fn()} />);
    await waitFor(() => expect(createAssistantRuntimeContext).toHaveBeenCalledWith({ assistant_id: 'assistant-1', debug: true }));
    expect(mcpActions.list).not.toHaveBeenCalled();
    await act(async () => {
        const data = await capture.beforeSend?.();
        expect(data?.[0]).toMatchObject({ inputs: { context_id: 'window-1', files: [] } });
    });
    expect(mcpActions.list).toHaveBeenCalledWith('window-1', expect.any(AbortSignal));
    fireEvent.change(screen.getByLabelText('assistantRuntime.upload'), { target: { files: [new File(['report'], 'report.txt')] } });
    await waitFor(() => expect(uploadAssistantRuntimeFile).toHaveBeenCalledWith('window-1', expect.any(File)));
    await waitFor(async () => expect((await capture.beforeSend?.())?.[0]).toMatchObject({ inputs: { context_id: 'window-1', files: [{ file_id: 'file-1' }] } }));
    view.unmount();
    expect(closeAssistantRuntimeContext).toHaveBeenCalledWith('window-1');
});

it('AC-08/11/19 blocks a failed image and sends the visible debug order after removal and reordering', async () => {
    vi.stubGlobal('localStorage', { getItem: vi.fn().mockReturnValue('') });
    vi.stubGlobal('URL', { createObjectURL: vi.fn().mockReturnValue('blob:preview'), revokeObjectURL: vi.fn() });
    vi.mocked(createAssistantRuntimeContext).mockResolvedValue({ context_id: 'window-2', expires_at: '' });
    vi.mocked(uploadAssistantRuntimeFile).mockRejectedValueOnce(new Error()).mockImplementation(async (_, file) => ({
        file_id: file.name, file_name: file.name, file_url: '/api/v1/assistant/runtime/files/' + file.name,
    }));
    const view = render(<TestChat assisId="assistant-2" guideQuestion={[]} onClear={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('assistantRuntime.upload'), { target: {
        files: ['bad.png', 'first.png', 'second.png'].map(name => new File([name], name, { type: 'image/png' })),
    } });
    await screen.findByText('assistantRuntime.uploadFailed');
    expect(capture.busy).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'bad.png · assistantRuntime.remove' }));
    await waitFor(() => expect(capture.busy).toBe(false));
    expect(screen.getAllByRole('img')).toHaveLength(2);
    expect(screen.getByText('assistantRuntime.notice')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'second.png · assistantRuntime.earlier' }));
    await act(async () => {
        expect((await capture.beforeSend?.())?.[0]).toMatchObject({ inputs: { files: [
            { file_id: 'second.png' }, { file_id: 'first.png' },
        ] } });
    });
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
});
