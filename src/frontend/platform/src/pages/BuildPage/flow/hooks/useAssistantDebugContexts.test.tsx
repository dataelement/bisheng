import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { createAssistantRuntimeContext, closeAssistantRuntimeContext, touchAssistantRuntimeContext } from '@/controllers/API/assistantRuntime';
import { useAssistantDebugContexts } from './useAssistantDebugContexts';

vi.mock('@/controllers/API/assistantRuntime', () => ({ createAssistantRuntimeContext: vi.fn(), closeAssistantRuntimeContext: vi.fn().mockResolvedValue({}), touchAssistantRuntimeContext: vi.fn().mockResolvedValue({}) }));
it('keeps canvas node contexts separate and revokes all of them when the window closes', async () => {
    vi.mocked(createAssistantRuntimeContext).mockImplementation(async scope => ({ context_id: `context-${scope.node_id}`, expires_at: '' }));
    const flow = { id: 'flow', nodes: [{ id: 'one', data: { type: 'agent' } }, { id: 'two', data: { type: 'agent' } }] };
    const { result, unmount } = renderHook(() => useAssistantDebugContexts(flow, 'test_window'));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.contexts).toEqual({ one: 'context-one', two: 'context-two' });
    act(() => window.dispatchEvent(new Event('pagehide')));
    expect(closeAssistantRuntimeContext).toHaveBeenCalledWith('context-one');
    expect(closeAssistantRuntimeContext).toHaveBeenCalledWith('context-two');
    unmount();
    expect(closeAssistantRuntimeContext).toHaveBeenCalledTimes(2);
    expect(touchAssistantRuntimeContext).not.toHaveBeenCalled();
});
