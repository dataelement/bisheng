// Codex review round 2 (P1-2, P2-8): a read issued before a save never restores the old
// value, and an offline save fails at once instead of waiting for the network.
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, onlineManager } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { getDefaultModel, saveDefaultModel, type DefaultModelState } from '~/api/dsh';
import { useDefaultModel } from './useDefaultModel';

jest.mock('~/api/dsh', () => ({ getDefaultModel: jest.fn(), saveDefaultModel: jest.fn() }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'u1' } }) }));

const pinned = (id: number): DefaultModelState => ({
    personal: { mode: 'model', model_id: id, unavailable: false },
    tenant: { model_id: null, visible: false },
    effective: { source: 'personal', model_id: id },
});

function setup() {
    const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    return { ...renderHook(() => useDefaultModel(), { wrapper }), client };
}

beforeEach(() => {
    jest.mocked(getDefaultModel).mockReset();
    jest.mocked(saveDefaultModel).mockReset();
    onlineManager.setOnline(undefined);
});

it('keeps a successful save when an older read answers afterwards', async () => {
    jest.mocked(getDefaultModel).mockResolvedValueOnce(pinned(1));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state?.effective.model_id).toBe(1));
    // The server answers what it holds when a read starts: 1 before the save commits, 2 after.
    let committed = false;
    const oldReads: ((state: DefaultModelState) => void)[] = [];
    jest.mocked(getDefaultModel).mockImplementation(() => (committed
        ? Promise.resolve(pinned(2))
        : new Promise((resolve) => { oldReads.push(resolve); })));
    void client.refetchQueries(['dsh-default-model', 'u1']);
    jest.mocked(saveDefaultModel).mockImplementationOnce(async () => { committed = true; return pinned(2); });
    await act(async () => { await result.current.save({ mode: 'model', model_id: 2 }); });
    // Every read that started before the commit now answers with the old value, last.
    await act(async () => oldReads.forEach((answer) => answer(pinned(1))));
    // Let the cache notifications settle; the stale answer must never become the value.
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(result.current.state?.effective.model_id).toBe(2);
    // A read after the save sees the saved value too.
    await act(async () => { await client.refetchQueries(['dsh-default-model', 'u1']); });
    expect(result.current.state?.effective.model_id).toBe(2);
});

it('ignores an older read failure after a save but still reports a fresh read failure', async () => {
    jest.mocked(getDefaultModel).mockResolvedValueOnce(pinned(1));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state).toEqual(pinned(1)));
    const key = ['dsh-default-model', 'u1'];
    let failRead: (error: Error) => void = () => undefined;
    jest.mocked(getDefaultModel).mockImplementationOnce(() => new Promise((_, reject) => { failRead = reject; }));
    const oldRead = client.refetchQueries(key);
    jest.mocked(saveDefaultModel).mockResolvedValueOnce(pinned(2));
    await act(async () => { await result.current.save({ mode: 'model', model_id: 2 }); });
    await waitFor(() => expect(result.current.state).toEqual(pinned(2)));
    await act(async () => { failRead(new Error('timeout')); await oldRead; });
    expect(client.getQueryState(key)?.status).toBe('success');
    expect(result.current.state).toEqual(pinned(2));

    jest.mocked(getDefaultModel).mockRejectedValueOnce(new Error('offline'));
    await act(async () => { await client.refetchQueries(key); });
    await waitFor(() => expect(result.current.state).toBeUndefined());
});

it('keeps the permissions a read observed after the save committed but before its response arrived', async () => {
    const saved = { ...pinned(2), personal: { ...pinned(2).personal, version: 1 } };
    const withdrawn: DefaultModelState = {
        ...saved, personal: { ...saved.personal, unavailable: true }, effective: { source: 'last', model_id: null },
    };
    jest.mocked(getDefaultModel).mockResolvedValueOnce(pinned(1));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state).toEqual(pinned(1)));
    let answer: (state: DefaultModelState) => void = () => undefined;
    jest.mocked(saveDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    let saving: Promise<unknown> = Promise.resolve();
    act(() => { saving = result.current.save({ mode: 'model', model_id: 2, version: 0 }); });
    await waitFor(() => expect(saveDefaultModel).toHaveBeenCalled());
    const key = ['dsh-default-model', 'u1'];
    jest.mocked(getDefaultModel).mockResolvedValueOnce(withdrawn);
    await act(async () => { await client.refetchQueries(key); });
    await waitFor(() => expect(result.current.state).toEqual(withdrawn));
    await act(async () => { answer(saved); await saving; });
    expect(client.getQueryData(key)).toEqual(withdrawn);
});

it.each([1, 2])('uses a delayed read of committed version %s even if it started before the save returned', async (version) => {
    const saved = { ...pinned(2), personal: { ...pinned(2).personal, version: 1 } };
    const newer: DefaultModelState = version === 1
        ? { ...saved, personal: { ...saved.personal, unavailable: true }, effective: { source: 'last', model_id: null } }
        : { ...pinned(3), personal: { ...pinned(3).personal, version } };
    jest.mocked(getDefaultModel).mockResolvedValueOnce(pinned(1));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state).toEqual(pinned(1)));
    let answer: (state: DefaultModelState) => void = () => undefined;
    jest.mocked(getDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    const reading = client.refetchQueries(['dsh-default-model', 'u1']);
    jest.mocked(saveDefaultModel).mockResolvedValueOnce(saved);
    await act(async () => { await result.current.save({ mode: 'model', model_id: 2, version: 0 }); });
    await waitFor(() => expect(result.current.state).toEqual(saved));
    await act(async () => { answer(newer); await reading; });
    await waitFor(() => expect(result.current.state).toEqual(newer));
});

it.each([true, false])('keeps a concurrent withdrawal while switching to the company default (save returns first: %s)', async (saveFirst) => {
    const key = ['dsh-default-model', 'u1'];
    const before: DefaultModelState = {
        personal: { mode: 'last', model_id: null, unavailable: false, version: 1 },
        tenant: { model_id: 1, visible: true },
        effective: { source: 'last', model_id: null },
    };
    const revoked: DefaultModelState = {
        ...before, tenant: { model_id: 1, visible: false }, effective: { source: 'last', model_id: null },
    };
    const saved: DefaultModelState = {
        ...before, personal: { ...before.personal, mode: null, version: 2 }, effective: { source: 'tenant', model_id: 1 },
    };
    jest.mocked(getDefaultModel).mockResolvedValueOnce(before);
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state).toEqual(before));
    let finishSave!: (state: DefaultModelState) => void;
    let finishRead!: (state: DefaultModelState) => void;
    jest.mocked(saveDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { finishSave = resolve; }));
    jest.mocked(getDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { finishRead = resolve; }));
    let saving!: Promise<unknown>;
    act(() => { saving = result.current.save({ mode: null, version: 1 }); });
    await waitFor(() => expect(finishSave).toBeDefined());
    const reading = client.refetchQueries(key);
    const completeSave = async () => { finishSave(saved); await saving; };
    const completeRead = async () => { finishRead(revoked); await reading; };
    await act(saveFirst ? completeSave : completeRead);
    await act(saveFirst ? completeRead : completeSave);
    await waitFor(() => expect(result.current.state).toEqual({ ...saved, tenant: revoked.tenant, effective: revoked.effective }));
    jest.mocked(getDefaultModel).mockResolvedValueOnce(saved);
    await act(async () => { await client.refetchQueries(key); });
    await waitFor(() => expect(result.current.state).toEqual(saved));
});

it.each([true, false])('keeps a withdrawal spanning two saves (second save returns first: %s)', async (saveFirst) => {
    const initial: DefaultModelState = {
        ...pinned(1), personal: { ...pinned(1).personal, version: 1 }, tenant: { model_id: 2, visible: true },
    };
    const revoked: DefaultModelState = {
        ...initial, personal: { ...initial.personal, unavailable: true }, effective: { source: 'tenant', model_id: 2 },
    };
    const last: DefaultModelState = {
        personal: { mode: 'last', model_id: null, unavailable: false, version: 3 },
        tenant: initial.tenant, effective: { source: 'last', model_id: null },
    };
    jest.mocked(getDefaultModel).mockResolvedValueOnce(initial);
    const client = new QueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result, rerender } = renderHook(({ stamp }) => useDefaultModel(stamp), { wrapper, initialProps: { stamp: 100 } });
    await waitFor(() => expect(result.current.state).toEqual(initial));
    let finishRead!: (state: DefaultModelState) => void;
    jest.mocked(getDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { finishRead = resolve; }));
    const key = ['dsh-default-model', 'u1'];
    const reading = client.refetchQueries(key);
    jest.mocked(saveDefaultModel).mockResolvedValueOnce({
        personal: { mode: null, model_id: null, unavailable: false, version: 2 },
        tenant: initial.tenant, effective: revoked.effective,
    });
    await act(async () => { await result.current.save({ mode: null, version: 1 }); });
    let finishSave!: (state: DefaultModelState) => void;
    jest.mocked(saveDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { finishSave = resolve; }));
    let saving!: Promise<unknown>;
    act(() => { saving = result.current.save({ mode: 'last', version: 2 }); });
    await waitFor(() => expect(finishSave).toBeDefined());
    const completeSave = async () => { finishSave(last); await saving; };
    const completeRead = async () => { finishRead(revoked); await reading; };
    await act(saveFirst ? completeSave : completeRead);
    await act(saveFirst ? completeRead : completeSave);
    await waitFor(() => expect(result.current.state?.personal).toEqual(last.personal));
    await waitFor(() => expect(result.current.withdrawn).toEqual(new Set(['1'])));
    // A freshly requested catalog can confirm a grant without another preference read.
    rerender({ stamp: 200 });
    expect(result.current.withdrawn.size).toBe(0);
    expect(result.current.state).toEqual(last);
    expect(getDefaultModel).toHaveBeenCalledTimes(2);
});

it('fails an offline save at once instead of queueing it until the network returns', async () => {
    jest.mocked(getDefaultModel).mockResolvedValue(pinned(1));
    const { result } = setup();
    await waitFor(() => expect(result.current.state).toBeDefined());
    onlineManager.setOnline(false);
    jest.mocked(saveDefaultModel).mockRejectedValueOnce(new Error('Network Error'));
    await act(async () => {
        await expect(result.current.save({ mode: 'last' })).rejects.toThrow('Network Error');
    });
    expect(saveDefaultModel).toHaveBeenCalledTimes(1);
    expect(result.current.saving).toBe(false);
});

// Codex review round 3 (P3-8): the failure is reported without waiting for the follow-up read.
it('ends a failed save before its re-read answers', async () => {
    jest.mocked(getDefaultModel).mockResolvedValueOnce(pinned(1));
    const { result } = setup();
    await waitFor(() => expect(result.current.state).toBeDefined());
    jest.mocked(getDefaultModel).mockImplementation(() => new Promise(() => undefined)); // the re-read hangs
    jest.mocked(saveDefaultModel).mockRejectedValueOnce(new Error('boom'));
    await act(async () => {
        await expect(result.current.save({ mode: 'last' })).rejects.toThrow('boom');
    });
    expect(result.current.saving).toBe(false);
});

// Codex review (minimal plan, P1-3): leaving the page while a read is in flight must not
// roll the cache back over a save made meanwhile.
it('keeps a save when the page unmounts with an older read still in flight', async () => {
    jest.mocked(getDefaultModel).mockResolvedValueOnce(pinned(1));
    const { result, client, unmount } = setup();
    await waitFor(() => expect(result.current.state?.effective.model_id).toBe(1));
    let answerOld: (state: DefaultModelState) => void = () => undefined;
    jest.mocked(getDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { answerOld = resolve; }));
    void client.refetchQueries(['dsh-default-model', 'u1']);
    jest.mocked(saveDefaultModel).mockResolvedValueOnce({ ...pinned(2), personal: { ...pinned(2).personal, version: 1 } });
    await act(async () => { await result.current.save({ mode: 'model', model_id: 2 }); });
    unmount();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(client.getQueryData<DefaultModelState>(['dsh-default-model', 'u1'])?.effective.model_id).toBe(2);
    await act(async () => answerOld(pinned(1)));
    expect(client.getQueryData<DefaultModelState>(['dsh-default-model', 'u1'])?.effective.model_id).toBe(2);
});

// Codex review (minimal plan, P1-4): a slow save answer does not replace a newer setting
// another device saved and this page has already read.
it('does not let an older save answer replace a newer version', async () => {
    const v = (id: number, version: number): DefaultModelState => ({ ...pinned(id), personal: { ...pinned(id).personal, version } });
    jest.mocked(getDefaultModel).mockResolvedValueOnce(v(1, 0));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state?.effective.model_id).toBe(1));
    let answerSave: (state: DefaultModelState) => void = () => undefined;
    jest.mocked(saveDefaultModel).mockImplementationOnce(() => new Promise((resolve) => { answerSave = resolve; }));
    let saving: Promise<unknown> = Promise.resolve();
    act(() => { saving = result.current.save({ mode: 'model', model_id: 2 }); });
    jest.mocked(getDefaultModel).mockResolvedValueOnce(v(3, 2));
    await act(async () => { await client.refetchQueries(['dsh-default-model', 'u1']); });
    await waitFor(() => expect(result.current.state?.effective.model_id).toBe(3));
    await act(async () => { answerSave(v(2, 1)); await saving; });
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(client.getQueryData<DefaultModelState>(['dsh-default-model', 'u1'])?.effective.model_id).toBe(3);
    expect(result.current.state?.effective.model_id).toBe(3);
});

// Codex review (P1): offline, the read pauses like the model list instead of failing over and
// over; a save still fails at once (see above).
it('does not read while offline', async () => {
    jest.mocked(getDefaultModel).mockResolvedValue(pinned(1));
    const { result, client } = setup();
    await waitFor(() => expect(result.current.state?.effective.model_id).toBe(1));
    jest.mocked(getDefaultModel).mockClear();
    onlineManager.setOnline(false);
    await act(async () => { void client.refetchQueries(['dsh-default-model', 'u1']); });
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(getDefaultModel).not.toHaveBeenCalled();
    expect(result.current.state?.effective.model_id).toBe(1);
});
