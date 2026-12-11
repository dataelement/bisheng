import { useCallback, useEffect, useMemo, useRef } from 'react';

export interface RuntimeContextReceipt {
    context_id: string;
    expires_at: string;
    upload_receipt?: string;
}
export interface RuntimeContextApi {
    create: () => Promise<RuntimeContextReceipt>;
    heartbeat: (id: string) => Promise<unknown>;
    close: (id: string) => Promise<unknown>;
}
interface RuntimeContextOptions {
    identity: string;
    debug: boolean;
    api: RuntimeContextApi;
    onError: (error: unknown) => void;
}
type Cycle = { identity: string; active: boolean; generation: number; promise?: Promise<RuntimeContextReceipt>; receipt?: RuntimeContextReceipt; closed: Set<string> };

/** One host window owns its context; formal conversation lifetime remains server-owned. */
export function useRuntimeContext({ identity, debug, api, onError }: RuntimeContextOptions) {
    const latest = useRef({ identity, api, onError });
    latest.current = { identity, api, onError };
    const cycle = useMemo<Cycle>(() => ({ identity, active: true, generation: 0, closed: new Set() }), [identity]);
    const getContext = useCallback(async () => {
        if (!cycle.active || cycle.identity !== latest.current.identity) throw new Error('Assistant context is closed');
        if (!debug && cycle.receipt && Date.parse(cycle.receipt.expires_at) <= Date.now() + 15000) {
            cycle.receipt = undefined;
            cycle.promise = undefined;
        }
        if (!cycle.promise) {
            const ownerApi = latest.current.api;
            const generation = cycle.generation;
            const pending = ownerApi.create().then(async receipt => {
                if (!cycle.active || cycle.generation !== generation) {
                    if (debug && !cycle.closed.has(receipt.context_id)) { cycle.closed.add(receipt.context_id); await ownerApi.close(receipt.context_id); }
                    throw new Error('Assistant context is closed');
                }
                cycle.receipt = receipt;
                return receipt;
            }).catch(error => { if (cycle.promise === pending) cycle.promise = undefined; throw error; });
            cycle.promise = pending;
        }
        return cycle.promise;
    }, [cycle, debug]);
    useEffect(() => {
        if (!cycle.active) { cycle.promise = undefined; cycle.receipt = undefined; }
        cycle.generation += 1;
        const generation = cycle.generation;
        cycle.active = true;
        const ownerApi = latest.current.api;
        const handleClose = () => {
            cycle.active = false;
            if (debug && cycle.receipt && !cycle.closed.has(cycle.receipt.context_id)) {
                cycle.closed.add(cycle.receipt.context_id);
                void ownerApi.close(cycle.receipt.context_id).catch(latest.current.onError);
            }
        };
        if (debug) void getContext().catch(error => { if (cycle.active && cycle.generation === generation) latest.current.onError(error); });
        const timer = debug ? window.setInterval(() => {
            if (cycle.active && cycle.receipt) void ownerApi.heartbeat(cycle.receipt.context_id).catch(latest.current.onError);
        }, 30_000) : undefined;
        window.addEventListener('pagehide', handleClose);
        return () => { window.removeEventListener('pagehide', handleClose); window.clearInterval(timer); handleClose(); };
    }, [cycle, debug, getContext]);
    return getContext;
}
