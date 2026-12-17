/**
 * The employee's default model for new conversations (personal setting → company default).
 * One query shared by the chat, the model picker and the settings page; a save
 * replaces the cached state so every reader switches at once.
 */
import { useMutation, useQuery, useQueryClient, type QueryState } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo } from 'react';
import {
    getDefaultModel,
    saveDefaultModel,
    type DefaultModelState,
    type DefaultModelUpdate,
} from '~/api/dsh';
import { useAuthContext } from '~/hooks/AuthContext';
import { modelConfigRefresh } from '~/hooks/queries/modelConfig';
import { QueryKeys } from '~/types/chat';

const queryKey = (userId: unknown) => ['dsh-default-model', userId];
const withdrawalKey = (userId: unknown) => ['dsh-withdrawn-chat-models', userId];
const DEFAULT_MODEL_UNAVAILABLE = 26177;

/** Model id that new conversations should start with, or null when the local last pick decides. */
export function effectiveDefaultId(state: DefaultModelState | undefined): string | null {
    const id = state?.effective.model_id;
    return state && state.effective.source !== 'last' && id != null ? String(id) : null;
}

/** The company default, but only when this employee can see it. */
export function tenantDefaultId(state: DefaultModelState | undefined): string | null {
    return state?.tenant.visible && state.tenant.model_id != null ? String(state.tenant.model_id) : null;
}

// Settings must describe exactly the same selection a new daily conversation will make.
export function newChatDefaults(state: DefaultModelState) {
    return {
        defaultId: effectiveDefaultId(state),
        adminDefaultId: state.personal.mode === 'last' ? tenantDefaultId(state) : null,
        firstFallback: true,
    };
}

/** "Set as default" for a model: picking the company default means following the company. */
export function pinUpdate(state: DefaultModelState | undefined, modelId: string | number): DefaultModelUpdate {
    return tenantDefaultId(state) === String(modelId)
        ? { mode: null }
        : { mode: 'model', model_id: Number(modelId) };
}

/** Models the server says this employee cannot use, even if a cached model list still has them. */
export function excludedModelIds(state: DefaultModelState | undefined): Set<string> {
    const ids = new Set<string>();
    if (state?.personal.unavailable && state.personal.model_id != null) ids.add(String(state.personal.model_id));
    if (state && !state.tenant.visible && state.tenant.model_id != null) ids.add(String(state.tenant.model_id));
    return ids;
}

// The version covers the preference only. A save checks permissions before
// committing, so never use it to undo a denial observed during that write.
function withConcurrentWithdrawals(
    saved: DefaultModelState,
    read: DefaultModelState,
    remember: (ids: string[]) => void,
): DefaultModelState {
    const denied = excludedModelIds(read);
    if (!denied.size) return saved;
    const personal = { ...saved.personal };
    const tenant = { ...saved.tenant };
    if (denied.has(String(tenant.model_id))) tenant.visible = false;
    if (denied.has(String(personal.model_id))) personal.unavailable = true;
    let effective = saved.effective;
    if (denied.has(String(effective.model_id))) {
        effective = personal.mode !== 'last' && tenant.visible
            ? { source: 'tenant', model_id: tenant.model_id }
            : { source: 'last', model_id: null };
    }
    // A pin removed by the save belongs to the catalog's withdrawal record.
    // Keeping it in the preference would hide it even after a fresh grant.
    denied.delete(String(tenant.model_id));
    denied.delete(String(personal.model_id));
    if (denied.size) remember([...denied]);
    return { personal, tenant, effective };
}

// A change to "last" removes the previous pin from the default-model response.
// That is not a grant. Remember withdrawals for this catalog revision across
// chat and settings until a fresh catalog or an explicit grant arrives.
type Withdrawals = {
    revision: string;
    read: string;
    ids: string[];
    pending?: { update: number; errors: number; ids: string[] };
};

// React Query can commit two responses in one millisecond. The count
// distinguishes those writes, the timestamp distinguishes recreated queries.
function revisionOf(query?: QueryState, updatedAt = query?.dataUpdatedAt) {
    return `${updatedAt ?? 0}:${query?.dataUpdateCount ?? 0}`;
}

// Only denials observed while this specific request was in flight outlive
// its response. Polling one unavailable model must not renew every old denial.
function pendingCatalog(
    catalog: QueryState | undefined,
    previous: Withdrawals['pending'],
    denied: Iterable<string>,
    retained: ReadonlySet<string>,
) {
    if (!catalog || catalog.fetchStatus === 'idle') return;
    const update = catalog.dataUpdateCount + 1;
    const errors = catalog.errorUpdateCount;
    const ids = new Set(denied);
    if (previous?.update === update && previous.errors === errors) {
        for (const id of previous.ids) if (retained.has(id)) ids.add(id);
    }
    return ids.size ? { update, errors, ids: [...ids] } : undefined;
}

function useWithdrawnModels(userId: unknown, state: DefaultModelState | undefined, readAt: number, catalogUpdatedAt?: number) {
    const client = useQueryClient();
    const key = useMemo(() => withdrawalKey(userId), [userId]);
    // This is local evidence tied to a catalog revision, not a remote request.
    // A stale model list can outlive React Query's inactive-query timeout.
    const { data: known } = useQuery<Withdrawals>({ queryKey: key, enabled: false, cacheTime: Infinity });
    // dataUpdatedAt is the arrival time. A list already in flight at the
    // withdrawal is not a fresh grant, even if it arrives after the denial.
    const catalog = client.getQueryState([QueryKeys.bishengConfig]);
    const revision = revisionOf(catalog, catalogUpdatedAt);
    const read = revisionOf(client.getQueryState(queryKey(userId)), readAt);
    const delayed = known?.pending && known.pending.update === catalog?.dataUpdateCount
        && (known.pending.errors === catalog.errorUpdateCount || catalog.status === 'error') ? known.pending.ids : undefined;
    const ids = useMemo(() => {
        const excluded = excludedModelIds(state);
        const retained = known && known.revision === revision ? known.ids : delayed;
        for (const id of retained ?? []) {
            if (known?.read === read || (id !== tenantDefaultId(state) && id !== effectiveDefaultId(state))) excluded.add(id);
        }
        return excluded;
    }, [known, state, read, revision, delayed]);
    useEffect(() => {
        if (!userId || catalogUpdatedAt == null) return;
        // Carry the denial onto the late result itself. Future failed refreshes
        // change the error counter, but leave this same list in the cache.
        if (known && delayed && known.revision !== revision && (!state || known.read === read)) {
            client.setQueryData<Withdrawals>(key, { revision, read: known.read, ids: delayed });
            return;
        }
        if (!state) return;
        // A catalog refresh alone must not stamp an old denial onto the new list.
        // If the next default read fails, only restrictions for this list survive.
        if (known?.read === read) {
            if (known.revision !== revision) return;
            if (known.ids.length === ids.size && known.ids.every((id) => ids.has(id))) return;
        }
        const pending = pendingCatalog(catalog, known?.pending, excludedModelIds(state), ids);
        client.setQueryData<Withdrawals>(key, { revision, read, ids: [...ids], pending });
    }, [client, key, userId, state, read, revision, catalogUpdatedAt, ids, known, catalog, delayed]);
    return ids;
}

/**
 * The models a daily conversation or the settings page may offer: the
 * cached list minus what the server says this employee can no longer use. When the list's
 * last refresh failed (React Query keeps the older list), only models the workbench config
 * still lists as visible count, if that config itself loaded.
 */
export function usableChatModels<T extends { id: string | number }>(
    models: T[],
    state: DefaultModelState | undefined,
    workbenchModels?: { id: string | number }[] | null,
    excluded: ReadonlySet<string> = excludedModelIds(state),
): T[] {
    const visible = workbenchModels ? new Set(workbenchModels.map((model) => String(model.id))) : null;
    return models.filter((model) => !excluded.has(String(model.id)) && (!visible || visible.has(String(model.id))));
}

/** "Your default XX is unavailable": the stored name when the server still knows it. */
export function unavailableCopy(state: DefaultModelState, fallback: string) {
    const name = state.personal.display_name;
    return {
        key: name ? 'defaultModel.unavailable' : 'defaultModel.unavailableUnnamed',
        options: { name: name ?? '', fallback },
    };
}

/**
 * Prefer the server version to request order. A read of the saved version checked
 * permissions after commit; the save checked them before commit. Order still
 * matters between reads of the same version, for older servers and for errors.
 */
// Saves advance the preference order, but only another read can supersede
// an in-flight permission check. One read can span several sequential saves.
const answerOrder = new Map<unknown, { issued: number; applied: number; lastRead: number }>();
function orderOf(userId: unknown) {
    let order = answerOrder.get(userId);
    if (!order) {
        order = { issued: 0, applied: 0, lastRead: 0 };
        answerOrder.set(userId, order);
    }
    return order;
}

export function useDefaultModel(catalogUpdatedAt?: number) {
    const { user } = useAuthContext();
    const queryClient = useQueryClient();
    const rememberWithdrawals = (rejected: string[]) => {
        const catalog = queryClient.getQueryState([QueryKeys.bishengConfig]);
        const revision = revisionOf(catalog, catalog?.dataUpdatedAt ?? catalogUpdatedAt);
        const read = revisionOf(queryClient.getQueryState(queryKey(user?.id)));
        queryClient.setQueryData<Withdrawals>(withdrawalKey(user?.id), (known) => {
            const ids = new Set(known?.revision === revision ? known.ids : []);
            for (const id of rejected) ids.add(id);
            const pending = pendingCatalog(catalog, known?.pending, rejected, ids);
            return { revision, read, ids: [...ids], pending };
        });
    };
    const query = useQuery({
        queryKey: queryKey(user?.id),
        // No abort signal on purpose: React Query cancels a read whose signal was consumed
        // when its last subscriber unmounts, and restores the state from before the read,
        // which can undo a save made meanwhile. A late answer is dropped by its ticket instead.
        queryFn: async () => {
            const order = orderOf(user?.id);
            const ticket = ++order.issued;
            let state: DefaultModelState;
            try {
                state = await getDefaultModel();
            } catch (error) {
                // React Query would mark even a newer saved value as failed.
                const cached = queryClient.getQueryData<DefaultModelState>(queryKey(user?.id));
                if (cached && ticket < order.applied) return cached;
                throw error;
            }
            const cached = queryClient.getQueryData<DefaultModelState>(queryKey(user?.id));
            const incoming = state.personal.version;
            const current = cached?.personal.version;
            if (cached && current != null && incoming != null) {
                if (incoming <= current && ticket < order.lastRead) return cached;
                if (incoming < current) {
                    if (ticket > order.applied) return cached;
                    order.lastRead = ticket;
                    return withConcurrentWithdrawals(cached, state, rememberWithdrawals);
                }
            } else if (cached && ticket < order.applied) {
                return cached;
            }
            order.applied = Math.max(ticket, order.applied);
            order.lastRead = Math.max(ticket, order.lastRead);
            return state;
        },
        enabled: Boolean(user?.id),
        // Same refresh policy as the model list it is resolved against: the company
        // default or the employee's setting may change elsewhere while this page stays open.
        ...modelConfigRefresh,
        // An older server has no such endpoint; the chat then behaves exactly as before.
        retry: false,
        // Default (online) network mode: offline, polling pauses like the model list does.
    });
    const mutation = useMutation({
        mutationFn: saveDefaultModel,
        // Offline fails at once (E9: say so and keep the old value) instead of queueing the
        // save until the network returns and applying it unasked.
        networkMode: 'always',
        // Include a read already in flight when the employee starts saving.
        onMutate: () => orderOf(user?.id).lastRead,
        onSuccess: (state, _update, readBeforeSave) => {
            const cached = queryClient.getQueryData<DefaultModelState>(queryKey(user?.id));
            if ((cached?.personal.version ?? -1) >= (state.personal.version ?? 0)) return;
            const order = orderOf(user?.id);
            const overlap = cached && readBeforeSave != null && order.lastRead > readBeforeSave;
            order.applied = ++order.issued;
            const saved = overlap ? withConcurrentWithdrawals(state, cached, rememberWithdrawals) : state;
            queryClient.setQueryData(queryKey(user?.id), saved);
        },
        // A failed answer does not prove nothing was stored; show what the server has.
        // Not awaited: the failure is reported now, the re-read lands when it lands.
        onError: (error, update) => {
            // A rejected candidate may be neither the saved pin nor the company
            // default. Re-reading those settings alone cannot recover this denial.
            if (update.mode === 'model' && (error as { status_code?: number } | null)?.status_code === DEFAULT_MODEL_UNAVAILABLE) {
                rememberWithdrawals([String(update.model_id)]);
            }
            void queryClient.invalidateQueries(queryKey(user?.id));
        },
    });
    const { mutateAsync } = mutation;
    const save = useCallback((update: DefaultModelUpdate) => mutateAsync(update), [mutateAsync]);
    const state = query.isError ? undefined : query.data;
    const withdrawn = useWithdrawnModels(user?.id, state, query.dataUpdatedAt, catalogUpdatedAt);
    return {
        /**
         * Undefined until loaded, when the server does not support default models, and while
         * reading it fails (a kept old answer must not outrank a newer company default).
         */
        state,
        // Settings still needs the prior selection when the follow-up read also fails.
        settingsState: query.isError && !(mutation.isError || mutation.isLoading) ? undefined : query.data,
        withdrawn,
        /** Loaded or failed — resolution may proceed either way. */
        settled: !user?.id || query.isSuccess || query.isError,
        saving: mutation.isLoading,
        save,
    };
}
