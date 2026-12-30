import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import ChatPane from './ChatPane';

const capture = vi.hoisted(() => ({
    select: vi.fn(),
    beforeSend: null as null | ((action: string, data: object) => Record<string, unknown>),
}));
vi.mock('./Chat', () => ({
    default: ({ onBeforSend }: { onBeforSend: typeof capture.beforeSend }) => { capture.beforeSend = onBeforSend; return null; },
}));
vi.mock('./messageStore', () => ({
    MessageStoreProvider: ({ children }: { children: ReactNode }) => children,
    useMessageStore: () => ({ changeChatId: capture.select }),
}));
vi.mock('../hooks/useAssistantDebugContexts', () => ({ useAssistantDebugContexts: () => ({ contexts: { agent_1: 'context' } }) }));
vi.mock('@/contexts/tabsContext', async () => ({ TabsContext: (await import('react')).createContext({}) }));
vi.mock('@/components/bs-comp/cardComponent/avatar', () => ({ default: () => null }));
afterEach(cleanup);

it('AC-09/18 binds each preview run to its debug panel while preserving the real chat id on saved runs', () => {
    const { rerender } = render(<ChatPane chatId="test_a" flow={{ id: 'flow' }} />);
    expect(capture.select).toHaveBeenCalledWith('test_a');
    for (const action of ['init_data', 'refresh_flow']) {
        const payload = capture.beforeSend?.(action, {});
        expect(payload).toMatchObject({ mcp_chat_id: 'test_a', execution_mode: 'preview', assistant_context_ids: { agent_1: 'context' } });
        expect(payload?.chat_id).toBeUndefined();
    }
    rerender(<ChatPane chatId="saved_chat" flow={{ id: 'flow' }} />);
    const saved = capture.beforeSend?.('init_data', {});
    expect(capture.select).toHaveBeenCalledWith('saved_chat');
    expect(saved).toMatchObject({ chat_id: 'saved_chat', execution_mode: 'saved' });
    expect(saved).not.toHaveProperty('mcp_chat_id');
});
