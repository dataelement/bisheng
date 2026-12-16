/**
 * The employee's default model for new conversations (personal setting → company default).
 * One query shared by the chat, the model picker and the settings page; a save
 * replaces the cached state so every reader switches at once.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import {
    getDefaultModel,
    saveDefaultModel,
    type DefaultModelState,
    type DefaultModelUpdate,
} from '~/api/dsh';
import { useAuthContext } from '~/hooks/AuthContext';
import { modelConfigRefresh } from '~/hooks/queries/modelConfig';

const queryKey = (userId: unknown) => ['dsh-default-model', userId];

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

/**
 * The models a new daily conversation may start on, and the settings page may offer: the
 * cached list minus what the server says this employee can no longer use. When the list's
 * last refresh failed (React Query keeps the older list), only models the workbench config
 * still lists as visible count, if that config itself loaded.
 */
export function usableChatModels<T extends { id: string | number }>(
    models: T[],
    state: DefaultModelState | undefined,
    workbenchModels?: { id: string | number }[] | null,
): T[] {
    const excluded = excludedModelIds(state);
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
 * Answer order per user, shared by every hook instance: reads (polling, refocus, the re-read
 * after a failed save) and saves. Every read or save takes a ticket when it starts;
 * an answer older than the newest one already applied is dropped (the cache keeps the newer
 * value), so a slow read can neither restore a model the server has since withdrawn nor
 * withdraw one it has since restored, nor undo a save. Not done by cancelling queries: a
 * cancelled read reverts the cache asynchronously and can land on top of the newer value.
 */
const answerOrder = new Map<unknown, { issued: number; applied: number }>();
function orderOf(userId: unknown) {
    let order = answerOrder.get(userId);
    if (!order) {
        order = { issued: 0, applied: 0 };
        answerOrder.set(userId, order);
    }
    return order;
}
const takeTicket = (userId: unknown) => ++orderOf(userId).issued;
/** Whether the answer with this ticket is the newest so far; if so, it becomes the applied one. */
function acceptAnswer(userId: unknown, ticket: number) {
    const order = orderOf(userId);
    if (ticket < order.applied) return false;
    order.applied = ticket;
    return true;
}

export function useDefaultModel() {
    const { user } = useAuthContext();
    const queryClient = useQueryClient();
    const query = useQuery({
        queryKey: queryKey(user?.id),
        // No abort signal on purpose: React Query cancels a read whose signal was consumed
        // when its last subscriber unmounts, and restores the state from before the read,
        // which can undo a save made meanwhile. A late answer is dropped by its ticket instead.
        queryFn: async () => {
            const ticket = takeTicket(user?.id);
            const state = await getDefaultModel();
            if (acceptAnswer(user?.id, ticket)) return state;
            return queryClient.getQueryData<DefaultModelState>(queryKey(user?.id)) ?? state;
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
        // The saved state is newer than any read issued before the save answered.
        // A slow answer must not replace a newer setting saved elsewhere and already read
        // here: the stored version only grows, so a lower one is older.
        onSuccess: (state) => {
            const cached = queryClient.getQueryData<DefaultModelState>(queryKey(user?.id));
            if ((cached?.personal.version ?? 0) > (state.personal.version ?? 0)) return;
            acceptAnswer(user?.id, takeTicket(user?.id));
            queryClient.setQueryData(queryKey(user?.id), state);
        },
        // A failed answer does not prove nothing was stored; show what the server has.
        // Not awaited: the failure is reported now, the re-read lands when it lands.
        onError: () => {
            void queryClient.invalidateQueries(queryKey(user?.id));
        },
    });
    const { mutateAsync } = mutation;
    const save = useCallback((update: DefaultModelUpdate) => mutateAsync(update), [mutateAsync]);
    return {
        /**
         * Undefined until loaded, when the server does not support default models, and while
         * reading it fails (a kept old answer must not outrank a newer company default).
         */
        state: query.isError ? undefined : query.data,
        /** Loaded or failed — resolution may proceed either way. */
        settled: !user?.id || query.isSuccess || query.isError,
        saving: mutation.isLoading,
        save,
    };
}
