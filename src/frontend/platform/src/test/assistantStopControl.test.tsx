import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { messagesForPresentation } from '@bisheng/chat/core';
import ChatInput from '@/components/bs-comp/chatComponent/ChatInput';
import { createMessageStore } from '@/components/bs-comp/chatComponent/messageStore';

let store: ReturnType<typeof createMessageStore>;

vi.mock('@/components/bs-comp/chatComponent/messageStore', async importOriginal => ({
    ...await importOriginal<typeof import('@/components/bs-comp/chatComponent/messageStore')>(),
    useMessageStore: (select?: (state: ReturnType<typeof store.getState>) => unknown) =>
        select ? select(store.getState()) : store.getState(),
}));
vi.mock('@bisheng/chat', () => ({
    ConversationComposer: ({ showStop, onStop }: { showStop: boolean; onStop: () => void }) =>
        showStop ? <button onClick={onStop}>Stop</button> : null,
}));
vi.mock('@/controllers/API', () => ({ getChatHistory: vi.fn() }));
vi.mock('@/controllers/request', () => ({ managementStreamUrl: (url: string) => url, showApiError: vi.fn() }));
vi.mock('@/contexts/locationContext', async () => ({
    locationContext: (await import('react')).createContext({ appConfig: {} }),
}));
vi.mock('@/hooks/useWorkbenchRuntimeConfig', () => ({ useWorkbenchRuntimeConfig: () => ({}) }));
vi.mock('@/components/voiceFunction/audioPlayerStore', () => ({ useAudioStore: () => ({ isLoading: false }) }));
vi.mock('@/components/voiceFunction/speechToText', () => ({ default: () => null }));
vi.mock('@/hooks/useVoiceDraft', () => ({
    useVoiceDraft: () => ({ busy: false, handleEdit: vi.fn(), compositionStart: vi.fn(), compositionEnd: vi.fn() }),
}));
vi.mock('@/util/utils', () => ({ formatDate: () => '2026-12-15' }));

class TestSocket {
    static current: TestSocket;
    onopen: (() => void) | null = null;
    onmessage: ((event: { data: string }) => void) | null = null;
    send = vi.fn();
    close = vi.fn();
    constructor() {
        TestSocket.current = this;
        queueMicrotask(() => this.onopen?.());
    }
}

beforeEach(() => {
    store = createMessageStore();
    store.setState({ chatId: 'test-chat', messages: [], hisMessages: [] });
    vi.stubGlobal('WebSocket', TestSocket);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('marks the running tool interrupted when Stop is clicked, before its late error end frame', async () => {
    render(<ChatInput wsUrl="localhost/assistant" onBeforSend={async () => [{}]} clear={false} form={false}
        inputForm={null} onClickClear={vi.fn()} composerAttachments={undefined} />);
    await waitFor(() => expect(TestSocket.current.send).toHaveBeenCalled());
    const frame = (data: Record<string, unknown>) => act(() => TestSocket.current.onmessage?.({
        data: JSON.stringify({ chat_id: 'test-chat', ...data }),
    }));
    frame({ type: 'start', category: 'tool', extra: 'code-call', message: { tool_key: 'bisheng_code_interpreter' } });
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));

    const presentation = () => messagesForPresentation(store.getState().messages, { mode: 'assistant', sessionKey: 'test-chat' });
    expect(presentation()[0].raw.interrupted).toBe(true);
    expect(TestSocket.current.send).toHaveBeenLastCalledWith(JSON.stringify({ action: 'stop' }));

    frame({ type: 'end', category: 'tool', extra: 'code-call', message: { tool_key: 'bisheng_code_interpreter', output: 'Error: ' } });
    frame({ type: 'close', category: 'processing', message: '' });
    expect(presentation()[0]).toMatchObject({ final: true, raw: { interrupted: true } });
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
});
