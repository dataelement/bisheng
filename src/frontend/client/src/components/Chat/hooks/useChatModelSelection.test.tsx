// Default model feature: a new daily chat starts on the default model, and falls back to the
// existing chain while the default model cannot be read.
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import { QueryKeys } from '~/types/chat';
import type { ReactNode } from 'react';
import { getDefaultModel, saveDefaultModel, type DefaultModelState } from '~/api/dsh';
import { pinFirstTurnModel, readAdminDefaultModelId } from '~/hooks/useChatModelResolution';
import { useDefaultModel } from '~/hooks/useDefaultModel';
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
        const { result } = renderHook(() => useChatModelSelection({
            conversationId: 'new', draftIdentity: 'd1', confirmedModels, bsConfig: { models: MODELS.slice(0, 2) } as never,
            user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: null, taskConversationModelId: null,
        }), { wrapper });
        return { result, client, setChatModel, selected: () => setChatModel.mock.calls.at(-1)?.[0]?.id };
    }
    beforeEach(() => { localStorage.clear(); sessionStorage.clear(); });

    it('excludes a hidden company default from both the picker and stale change events', async () => {
        const { result, selected, setChatModel } = start();
        await waitFor(() => expect(result.current.models).toEqual([MODELS[1]]));
        expect(selected()).toBe(2);
        setChatModel.mockClear();
        act(() => {
            result.current.handleModelChange('1');
            result.current.handleModelAutoChange(1);
        });
        expect(setChatModel).not.toHaveBeenCalled();
        expect(localStorage.getItem('bs:u1:chatModel')).toBeNull();
        expect(sessionStorage.getItem('bs:u1:convModel:daily:new:d1')).toBeNull();
    });

    it('starts only on a model the workbench config still lists', async () => {
        const followNone: DefaultModelState = { ...hiddenCompany, tenant: { model_id: null, visible: false } };
        const { result, selected } = start([{ id: '2' }], followNone);
        await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
        expect(result.current.models).toEqual([MODELS[1]]);
        act(() => { result.current.handleModelChange(1); });
        expect(selected()).toBe(2);
    });

    it('keeps an imported model on the draft without replacing the last main-chat pick', async () => {
        localStorage.setItem('bs:u1:chatModel', '1');
        const { result, selected, client } = start(null, followCompany(1));
        await waitFor(() => expect(client.getQueryData(['dsh-default-model', 'u1'])).toEqual(followCompany(1)));
        act(() => { result.current.handleModelChange(2, 'draft'); });
        expect(selected()).toBe(2);
        expect(sessionStorage.getItem('bs:u1:convModel:daily:new:d1')).toBe('2');
        expect(localStorage.getItem('bs:u1:chatModel')).toBe('1');
        act(() => { result.current.handleModelChange(2); });
        expect(localStorage.getItem('bs:u1:chatModel')).toBe('2');
    });

    it('replaces a manual pick only when it becomes unavailable and accepts it again after recovery', async () => {
        const { result, client, selected } = start(null, followCompany(2));
        const key = ['dsh-default-model', 'u1'];
        await waitFor(() => expect(client.getQueryData(key)).toEqual(followCompany(2)));
        act(() => { result.current.handleModelChange('1'); });
        expect(selected()).toBe(1);
        const withdrawn: DefaultModelState = {
            ...followCompany(2), personal: { mode: 'model', model_id: 1, unavailable: true },
        };
        act(() => { client.setQueryData(key, withdrawn); });
        await waitFor(() => expect(selected()).toBe(2));
        expect(sessionStorage.getItem('bs:u1:convModel:daily:new:d1')).toBeNull();
        act(() => { client.setQueryData(key, {
            ...followCompany(2), personal: { mode: 'model', model_id: 1, unavailable: false },
            effective: { source: 'personal', model_id: 1 },
        }); });
        await waitFor(() => expect(result.current.models).toHaveLength(2));
        act(() => { result.current.handleModelChange(1); });
        expect(selected()).toBe(1);
        expect(localStorage.getItem('bs:u1:chatModel')).toBe('1');
    });

    it.each([26177, 26130])('only rejects a stale last pick on an explicit denial (save error %s)', async (status_code) => {
        const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
        const key = ['dsh-default-model', 'u1'];
        const last: DefaultModelState = {
            ...followCompany(2), personal: { mode: 'last', model_id: null, unavailable: false, version: 1 },
            effective: { source: 'last', model_id: null },
        };
        client.setQueryData(key, last);
        localStorage.setItem('bs:u1:chatModel', '1');
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        const { result, rerender } = renderHook(({ draft }) => ({
            settings: useDefaultModel(100),
            chat: useChatModelSelection({
                conversationId: 'new', draftIdentity: draft, bsConfig: { models: MODELS } as never, catalogUpdatedAt: 100,
                user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: '2', taskConversationModelId: null,
            }),
        }), { wrapper, initialProps: { draft: 'first' } });
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(1);
        jest.mocked(saveDefaultModel).mockRejectedValueOnce(Object.assign(new Error('save failed'), { status_code }));
        jest.mocked(getDefaultModel).mockResolvedValueOnce(last);
        await act(async () => {
            await expect(result.current.settings.save({ mode: 'model', model_id: 1, version: 1 })).rejects.toMatchObject({ status_code });
        });
        await waitFor(() => expect(client.getQueryState(key)?.dataUpdateCount).toBe(2));
        rerender({ draft: 'second' });
        const denied = status_code === 26177;
        expect(result.current.settings.state).toEqual(last);
        expect(result.current.chat.models).toEqual(denied ? MODELS.slice(1) : MODELS);
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(denied ? 2 : 1);
        expect(result.current.chat.handleModelChange(1)).toBe(!denied);
        act(() => { client.setQueryData(key, followCompany(1)); });
        await waitFor(() => expect(result.current.chat.models).toEqual(MODELS));
    });

    it('retains withdrawals after inactive queries expire while the same stale catalog is still in use', async () => {
        const client = new QueryClient({
            defaultOptions: { queries: { cacheTime: 5 } },
            logger: { log: () => undefined, warn: () => undefined, error: () => undefined },
        });
        const key = ['dsh-default-model', 'u1'];
        const last: DefaultModelState = {
            ...followCompany(2), personal: { mode: 'last', model_id: null, unavailable: false, version: 2 },
            effective: { source: 'last', model_id: null },
        };
        client.setQueryData(key, {
            ...followCompany(2), personal: { mode: 'model', model_id: 1, unavailable: true, version: 1 },
        });
        localStorage.setItem('bs:u1:chatModel', '1');
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        const { result } = renderHook(() => useChatModelSelection({
            conversationId: 'new', draftIdentity: 'test', bsConfig: { models: MODELS } as never, catalogUpdatedAt: 100,
            user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: '2', taskConversationModelId: null,
        }), { wrapper });
        expect(result.current.models).toEqual(MODELS.slice(1));
        jest.mocked(getDefaultModel).mockRejectedValueOnce(new Error('timeout'));
        await act(async () => { await client.refetchQueries(key); });
        await act(async () => { await new Promise((resolve) => setTimeout(resolve, 30)); });
        jest.mocked(getDefaultModel).mockResolvedValueOnce(last);
        await act(async () => { await client.refetchQueries(key); });
        await waitFor(() => expect(client.getQueryData(key)).toEqual(last));
        expect(result.current.models).toEqual(MODELS.slice(1));
        expect(result.current.handleModelChange(1)).toBe(false);
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
    });

    it('keeps a withdrawal across a change to last and remount until the catalog refreshes', async () => {
        const client = new QueryClient();
        const key = ['dsh-default-model', 'u1'];
        const last: DefaultModelState = {
            ...followCompany(2), personal: { mode: 'last', model_id: null, unavailable: false, version: 2 },
            effective: { source: 'last', model_id: null },
        };
        client.setQueryData(key, {
            ...followCompany(2), personal: { mode: 'model', model_id: 1, unavailable: true, version: 1 },
        });
        localStorage.setItem('bs:u1:chatModel', '1');
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        const useDraft = ({ stamp }: { stamp: number }) => useChatModelSelection({
            conversationId: 'new', draftIdentity: 'test', bsConfig: { models: MODELS } as never, catalogUpdatedAt: stamp,
            user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: '2', taskConversationModelId: null,
        });
        const view = renderHook(useDraft, { wrapper, initialProps: { stamp: 100 } });
        expect(view.result.current.models).toEqual(MODELS.slice(1));
        view.unmount();
        act(() => { client.setQueryData(key, last); });
        const { result, rerender } = renderHook(useDraft, { wrapper, initialProps: { stamp: 100 } });
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
        expect(result.current.models).toEqual(MODELS.slice(1));
        expect(result.current.handleModelChange(1)).toBe(false);
        rerender({ stamp: 200 });
        expect(result.current.models).toEqual(MODELS);
        expect(result.current.handleModelChange(1)).toBe(true);
    });

    it.each([true, false])('restores history only on a fresh list if the default read fails (list first: %s)', async (listFirst) => {
        const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
        const key = ['dsh-default-model', 'u1'];
        client.setQueryData(key, hiddenCompany);
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        const { result, rerender } = renderHook(({ id, stamp }: { id: string; stamp: number }) => useChatModelSelection({
            conversationId: id, bsConfig: { models: MODELS } as never, catalogUpdatedAt: stamp,
            user: { id: 'u1' } as never, modelMode: 'daily', adminDefaultModelId: '2', taskConversationModelId: null,
            setChatModel,
        }), { wrapper, initialProps: { id: 'new', stamp: 100 } });
        expect(result.current.models).toEqual(MODELS.slice(1));
        if (listFirst) rerender({ id: 'new', stamp: 200 });
        jest.mocked(getDefaultModel).mockRejectedValueOnce(new Error('timeout'));
        await act(async () => { await client.refetchQueries(key); });
        await waitFor(() => expect(client.getQueryState(key)?.status).toBe('error'));
        if (!listFirst) expect(result.current.handleModelChange(1)).toBe(false);
        localStorage.setItem('bs:u1:convModel:daily:saved', '1');
        rerender({ id: 'saved', stamp: 200 });
        expect(result.current.models).toEqual(MODELS);
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(1);
        expect(localStorage.getItem('bs:u1:convModel:daily:saved')).toBe('1');
    });

    it.each(['last', 'timeout', 'batched timeout'])('a pre-withdrawal list arriving late cannot re-enable a model after %s', async (action) => {
        const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
        const key = ['dsh-default-model', 'u1'];
        const catalog = [QueryKeys.bishengConfig];
        const list = { models: MODELS };
        client.setQueryData(key, followCompany(1));
        client.setQueryData(catalog, list, { updatedAt: 100 });
        localStorage.setItem('bs:u1:chatModel', '1');
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        let finish!: (value: typeof list) => void;
        let fail!: (reason: Error) => void;
        const { result, rerender } = renderHook(({ draft }) => {
            const config = useQuery({
                queryKey: catalog, staleTime: Infinity, retry: false,
                queryFn: () => new Promise<typeof list>((resolve, reject) => { finish = resolve; fail = reject; }),
            });
            return useChatModelSelection({
                conversationId: 'new', draftIdentity: draft, bsConfig: config.data as never, catalogUpdatedAt: config.dataUpdatedAt,
                confirmedModels: config.isError ? MODELS : null,
                user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: '2', taskConversationModelId: null,
            });
        }, { wrapper, initialProps: { draft: 'first' } });
        const pending = client.refetchQueries(catalog);
        jest.mocked(getDefaultModel).mockResolvedValueOnce(hiddenCompany);
        if (action === 'batched timeout') {
            // Both replies land before React renders, in the same millisecond as the cached default.
            const clock = jest.spyOn(Date, 'now').mockReturnValue(client.getQueryState(key)!.dataUpdatedAt);
            try {
                await act(async () => { await client.refetchQueries(key); finish(list); await pending; });
            } finally {
                clock.mockRestore();
            }
        } else {
            await act(async () => { await client.refetchQueries(key); });
            await waitFor(() => expect(result.current.models).toEqual(MODELS.slice(1)));
            await act(async () => { finish(list); await pending; });
        }
        await waitFor(() => expect(result.current.models).toEqual(MODELS.slice(1)));
        if (action === 'last') {
            jest.mocked(getDefaultModel).mockResolvedValueOnce({
                ...followCompany(2), personal: { mode: 'last', model_id: null, unavailable: false, version: 2 },
                effective: { source: 'last', model_id: null },
            });
        } else {
            jest.mocked(getDefaultModel).mockRejectedValueOnce(new Error('timeout'));
        }
        await act(async () => { await client.refetchQueries(key); });
        await waitFor(() => expect(client.getQueryState(key)?.status).toBe(action === 'last' ? 'success' : 'error'));
        expect(result.current.models).toEqual(MODELS.slice(1));
        expect(result.current.handleModelChange(1)).toBe(false);
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
        // Failed refreshes do not change the list. A new draft must still reject the stale id.
        for (const draft of ['second', 'third']) {
            const retry = client.refetchQueries(catalog);
            await act(async () => { fail(new Error('list timeout')); await retry; });
            rerender({ draft });
            expect(result.current.models).toEqual(MODELS.slice(1));
            expect(result.current.handleModelChange(1)).toBe(false);
            expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
        }
        // A list requested after the withdrawal can confirm a real grant.
        const refresh = client.refetchQueries(catalog);
        if (action === 'last') {
            jest.mocked(getDefaultModel).mockResolvedValueOnce(client.getQueryData<DefaultModelState>(key)!);
            await act(async () => { await client.refetchQueries(key); });
        }
        await act(async () => { finish(list); await refresh; });
        await waitFor(() => expect(result.current.models).toEqual(MODELS));
    });

    it.each([true, false])('restores a former pin even while the company model is still hidden (defaults first: %s)', async (defaultsFirst) => {
        const client = new QueryClient();
        const key = ['dsh-default-model', 'u1'];
        const catalog = [QueryKeys.bishengConfig];
        const list = { models: MODELS.slice(0, 1) };
        const last: DefaultModelState = {
            ...hiddenCompany, tenant: { model_id: 2, visible: false },
            personal: { mode: 'last', model_id: null, unavailable: false, version: 2 },
        };
        client.setQueryData(key, {
            ...last, personal: { mode: 'model', model_id: 1, unavailable: true, version: 1 },
        });
        client.setQueryData(catalog, list, { updatedAt: 100 });
        const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
        const setChatModel = jest.fn();
        let finish!: (value: typeof list) => void;
        const { result } = renderHook(() => {
            const config = useQuery({
                queryKey: catalog, staleTime: Infinity,
                queryFn: () => new Promise<typeof list>((resolve) => { finish = resolve; }),
            });
            return useChatModelSelection({
                conversationId: 'new', draftIdentity: 'test', bsConfig: config.data as never, catalogUpdatedAt: config.dataUpdatedAt,
                user: { id: 'u1' } as never, setChatModel, modelMode: 'daily', adminDefaultModelId: null, taskConversationModelId: null,
            });
        }, { wrapper });
        act(() => { client.setQueryData(key, last); });
        await waitFor(() => expect(result.current.models).toEqual([]));
        const refresh = client.refetchQueries(catalog);
        jest.mocked(getDefaultModel).mockResolvedValueOnce(last);
        const poll = async () => {
            await act(async () => { await client.refetchQueries(key); });
            await waitFor(() => expect(client.getQueryState(key)?.dataUpdateCount).toBe(3));
        };
        if (defaultsFirst) await poll();
        await act(async () => { finish(list); await refresh; });
        if (!defaultsFirst) await poll();
        await waitFor(() => expect(result.current.models).toEqual(list.models));
        expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(1);
        expect(result.current.handleModelChange(2)).toBe(false);
    });

    it('does not fall back to the raw cache when the workbench confirms no models', () => {
        const { result, setChatModel } = start([]);
        expect(result.current.models).toEqual([]);
        act(() => { result.current.handleModelChange(2); });
        expect(setChatModel).not.toHaveBeenCalled();
    });
});

it('uses a fallback during withdrawal and restores the recorded history model after a grant', () => {
    localStorage.clear();
    pinFirstTurnModel('u1', 'draft', 'history', 2);
    const client = new QueryClient();
    client.setQueryData(['dsh-default-model', 'u1'], followCompany(1));
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const setChatModel = jest.fn();
    const { result, rerender } = renderHook(({ confirmed }: { confirmed: { id: string }[] | null }) => useChatModelSelection({
        conversationId: 'history', confirmedModels: confirmed, bsConfig: { models: MODELS } as never,
        user: { id: 'u1' } as never, modelMode: 'daily', adminDefaultModelId: '1', taskConversationModelId: null,
        setChatModel,
    }), { wrapper, initialProps: { confirmed: null as { id: string }[] | null } });
    expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
    rerender({ confirmed: [{ id: '1' }] });
    expect(result.current.models).toEqual([MODELS[0]]);
    expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(1);
    expect(result.current.handleModelChange(2)).toBe(false);
    expect(localStorage.getItem('bs:u1:convModel:daily:history')).toBe('2');
    rerender({ confirmed: null });
    expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(2);
    rerender({ confirmed: [{ id: '1' }] });
    act(() => { result.current.handleModelChange(1); });
    rerender({ confirmed: null });
    expect(setChatModel.mock.calls.at(-1)?.[0]?.id).toBe(1);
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
