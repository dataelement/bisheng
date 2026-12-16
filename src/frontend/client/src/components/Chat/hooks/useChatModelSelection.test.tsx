// Default model feature: a new daily chat starts on the default model, and falls back to the
// existing chain while the default model cannot be read.
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { getDefaultModel, type DefaultModelState } from '~/api/dsh';
import { readAdminDefaultModelId } from '~/hooks/useChatModelResolution';
import { useChatModelSelection } from './useChatModelSelection';

jest.mock('~/api/dsh', () => ({ getDefaultModel: jest.fn(), saveDefaultModel: jest.fn() }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'u1' } }) }));

const MODELS = [{ id: '1', displayName: 'A' }, { id: '2', displayName: 'B' }, { id: '3', displayName: 'C' }];
const followCompany = (id: number): DefaultModelState => ({
    personal: { mode: null, model_id: null, unavailable: false },
    tenant: { model_id: id, visible: true },
    effective: { source: 'tenant', model_id: id },
});

// Codex review (P1): a failing read must not keep an old company default in charge.
it('falls back to the workbench company default while the default model cannot be read, and returns after', async () => {
    localStorage.clear();
    jest.mocked(getDefaultModel).mockResolvedValueOnce(followCompany(1));
    const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const setChatModel = jest.fn();
    const { rerender } = renderHook(({ admin, draft }: { admin: string | null; draft: string }) => useChatModelSelection({
        conversationId: 'new', draftIdentity: draft, bsConfig: { models: MODELS } as never, user: { id: 'u1' } as never,
        setChatModel, modelMode: 'daily', adminDefaultModelId: admin, taskConversationModelId: null,
    }), { wrapper, initialProps: { admin: '1' as string | null, draft: 'd1' } });
    const sent = () => setChatModel.mock.calls.at(-1)?.[0]?.id;
    await waitFor(() => expect(sent()).toBe(1));
    // The company default moves to B; the workbench config has it, the default-model read fails.
    jest.mocked(getDefaultModel).mockRejectedValueOnce(new Error('timeout'));
    await act(async () => { await client.refetchQueries(['dsh-default-model', 'u1']); });
    rerender({ admin: '2', draft: 'd2' }); // a new chat
    await waitFor(() => expect(sent()).toBe(2));
    // The read recovers.
    jest.mocked(getDefaultModel).mockResolvedValueOnce(followCompany(3));
    await act(async () => { await client.refetchQueries(['dsh-default-model', 'u1']); });
    rerender({ admin: '2', draft: 'd3' }); // the next new chat
    await waitFor(() => expect(sent()).toBe(3));
});

// Codex review (P1): under "Not set" the company default from the default-model state backs a
// missing last pick even when the workbench config (the usual source) fails to load.
describe('"Not set" with the workbench config unavailable', () => {
    const notSet = (company: number | null): DefaultModelState => ({
        personal: { mode: 'last', model_id: null, unavailable: false },
        tenant: { model_id: company, visible: company !== null },
        effective: { source: 'last', model_id: null },
    });
    function start(state: DefaultModelState) {
        jest.mocked(getDefaultModel).mockResolvedValue(state);
        const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        renderHook(() => useChatModelSelection({
            conversationId: 'new', draftIdentity: 'd1', bsConfig: { models: MODELS } as never, user: { id: 'u1' } as never,
            setChatModel, modelMode: 'daily', adminDefaultModelId: null, taskConversationModelId: null,
        }), { wrapper });
        return () => setChatModel.mock.calls.at(-1)?.[0]?.id;
    }
    beforeEach(() => localStorage.clear());

    it('uses the company default without a last pick', async () => {
        const sent = start(notSet(2));
        await waitFor(() => expect(sent()).toBe(2));
    });

    it('keeps the last pick above it', async () => {
        localStorage.setItem('bs:u1:chatModel', '1');
        const sent = start(notSet(2));
        await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
        await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
        expect(sent()).toBe(1);
    });

    it('lands on the first model without a company default', async () => {
        const sent = start(notSet(null));
        await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
        await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
        expect(sent()).toBe(1);
    });
});

// A stale list's first model may be one the employee lost; never start on it.
describe('a model list kept from before a failed refresh', () => {
    const hiddenCompany: DefaultModelState = {
        personal: { mode: null, model_id: null, unavailable: false },
        tenant: { model_id: 1, visible: false },
        effective: { source: 'last', model_id: null },
    };
    function start(confirmedModels?: { id: string }[] | null, state: DefaultModelState = hiddenCompany) {
        jest.mocked(getDefaultModel).mockResolvedValue(state);
        const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        renderHook(() => useChatModelSelection({
            conversationId: 'new', draftIdentity: 'd1', confirmedModels, bsConfig: { models: MODELS.slice(0, 2) } as never,
            user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: null, taskConversationModelId: null,
        }), { wrapper });
        return () => setChatModel.mock.calls.at(-1)?.[0]?.id;
    }
    beforeEach(() => localStorage.clear());

    it('skips a model the default-model state marks unavailable', async () => {
        const sent = start();
        await waitFor(() => expect(sent()).toBe(2));
    });

    it('starts only on a model the workbench config still lists', async () => {
        const followNone: DefaultModelState = { ...hiddenCompany, tenant: { model_id: null, visible: false } };
        const sent = start([{ id: '2' }], followNone);
        await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
        await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
        expect(sent()).toBe(2);
    });
});

it('keeps the workbench fallback for history with a stale list, and the last option without a workbench', () => {
    localStorage.clear();
    const client = new QueryClient();
    client.setQueryData(['dsh-default-model', 'u1'], followCompany(1));
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const setChatModel = jest.fn();
    const { rerender } = renderHook(({ id, config }: { id: string; config?: unknown }) => useChatModelSelection({
        conversationId: id, bsConfig: { models: MODELS } as never, user: { id: 'u1' } as never,
        setChatModel, modelMode: 'daily', adminDefaultModelId: readAdminDefaultModelId(config, 'daily'),
        taskConversationModelId: null,
    }), { wrapper, initialProps: { id: 'history-a', config: { chat_default_model_id: null, models: [MODELS[1]] } as unknown } });
    expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
    rerender({ id: 'history-b', config: undefined });
    expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(3);
});
