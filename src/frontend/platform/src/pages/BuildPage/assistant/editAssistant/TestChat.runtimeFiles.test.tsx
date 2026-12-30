import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { createAssistantRuntimeContext, closeAssistantRuntimeContext, uploadAssistantRuntimeFile } from '@/controllers/API/assistantRuntime';
import { mcpActions } from '@/controllers/API/mcp';
import TestChat from './TestChat';
import type { ReactNode } from 'react';

const capture = vi.hoisted(() => ({ beforeSend: null as null | (() => Promise<[Record<string, unknown>, string]>) }));
vi.mock('@/controllers/API/assistantRuntime', () => ({ createAssistantRuntimeContext: vi.fn(), closeAssistantRuntimeContext: vi.fn().mockResolvedValue({}), touchAssistantRuntimeContext: vi.fn().mockResolvedValue({}), uploadAssistantRuntimeFile: vi.fn() }));
vi.mock('@/controllers/API/mcp', () => ({ mcpActions: { list: vi.fn().mockResolvedValue([]) } }));
vi.mock('@/components/bs-comp/chatComponent', () => ({ default: (props: { onBeforSend: typeof capture.beforeSend; composerAttachments: { view: ReactNode }; composerNotice: ReactNode }) => {
    capture.beforeSend = props.onBeforSend;
    return <>{props.composerNotice}{props.composerAttachments.view}</>;
} }));
vi.mock('@/components/bs-comp/chatComponent/messageStore', () => ({ useMessageStore: () => ({ messages: [], changeChatId: vi.fn(), inputLocked: false }) }));
vi.mock('@/components/bs-comp/cardComponent/avatar', () => ({ default: () => null }));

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
