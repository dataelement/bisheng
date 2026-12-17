/**
 * Per-conversation model resolution.
 *
 * The model picker used to be remembered per USER (`bs:{uid}:chatModel` /
 * `bs:{uid}:taskModel`), so switching the model in conversation A also changed
 * what conversation B showed, and opening a historical conversation displayed
 * whatever was picked last instead of the model that conversation actually ran
 * on. This module narrows the scope to user x mode x conversation.
 *
 * Resolution order (highest first):
 *  1. conversation record  — `bs:{uid}:convModel:{mode}:{convId}`, this user's
 *     explicit pick inside THIS conversation
 *  2. server value         — task conversations only: `linsight_session_version.model`,
 *     the model the last turn really executed with (survives a device switch)
 *  3. default model        — new daily conversations only: the employee's default
 *     model, or the company default while the employee has set none (`useDefaultModel`,
 *     `effective`); under "Not set" this layer is empty and the chain goes on as before
 *  4. user record          — `bs:{uid}:chatModel` / `bs:{uid}:taskModel`, the
 *     last pick anywhere; this is what makes a NEW conversation inherit it
 *  5. admin default        — `chat_default_model_id` / `linsight_default_model_id`
 *  6. positional fallback  — first option for tasks and new daily chats with default
 *     model support; last option for legacy daily chats and panels
 *
 * No Recoil here (the store is frozen): this module owns the computation plus
 * localStorage, and hands the winner back through a callback so the caller keeps
 * writing the existing `chatModel` atom.
 */
import { useCallback, useEffect, useRef } from 'react';

export type ChatModelMode = 'daily' | 'task';

export interface ChatModelOption {
    id: string | number;
    name?: string;
    displayName?: string;
}

/** Which layer won. `default` and everything below `user` are applied defaults, not picks. */
export type ChatModelSource = 'conv' | 'server' | 'default' | 'user' | 'admin' | 'fallback' | 'none';

type StorableSource = Extract<ChatModelSource, 'conv' | 'user'>;

const conversationKey = (userId: string, mode: ChatModelMode, conversationId: string) =>
    `bs:${userId}:convModel:${mode}:${conversationId}`;

const userKey = (userId: string, mode: ChatModelMode) =>
    `bs:${userId}:${mode === 'task' ? 'taskModel' : 'chatModel'}`;

/**
 * A new daily draft's own record (its pick), by `draftIdentity`. Kept in this tab only
 * (sessionStorage): another draft, here or in another tab, never inherits it.
 */
const draftRecordId = (draftIdentity: string) => `new:${draftIdentity}`;
const storageFor = (key: string): Storage =>
    key.includes(':convModel:daily:new:') ? sessionStorage : localStorage;

/**
 * Conversation records whose write failed (quota, private mode), kept in memory so the page
 * still holds them instead of letting the next turn fall back to another layer. Only a
 * fallback: a successful write clears it, and a change made in another tab invalidates it.
 */
const conversationMemory = new Map<string, string>();
const isConversationKey = (key: string) => key.includes(':convModel:');
if (typeof window !== 'undefined') {
    window.addEventListener('storage', (event) => {
        if (event.key === null) conversationMemory.clear();
        else conversationMemory.delete(event.key);
    });
}

function readKey(key: string): string | null {
    const remembered = conversationMemory.get(key);
    if (remembered !== undefined) return remembered;
    try {
        return storageFor(key).getItem(key);
    } catch {
        return null;
    }
}

function writeKey(key: string, value: string): void {
    try {
        storageFor(key).setItem(key, value);
        conversationMemory.delete(key);
    } catch {
        // Private mode / quota: the picker still works; a conversation record holds for this page.
        if (isConversationKey(key)) conversationMemory.set(key, value);
    }
}

function dropKey(key: string): void {
    conversationMemory.delete(key);
    try {
        storageFor(key).removeItem(key);
    } catch { /* ignore */ }
}

export function readConversationModel(
    userId: string,
    mode: ChatModelMode,
    conversationId: string,
): string | null {
    return readKey(conversationKey(userId, mode, conversationId));
}

export function writeConversationModel(
    userId: string,
    mode: ChatModelMode,
    conversationId: string,
    modelId: string | number,
): void {
    writeKey(conversationKey(userId, mode, conversationId), String(modelId));
}

export function readUserModel(userId: string, mode: ChatModelMode): string | null {
    return readKey(userKey(userId, mode));
}

export function writeUserModel(userId: string, mode: ChatModelMode, modelId: string | number): void {
    writeKey(userKey(userId, mode), String(modelId));
}

/**
 * Carry a conversation's records to another id, for both modes.
 *
 * A first turn is composed under the id `new`; the URL is only rewritten to the
 * real id once the backend has assigned one. Without this the pick made while
 * composing would be stranded in the `new` bucket and the freshly created
 * conversation would resolve from the user record instead.
 */
export function moveConversationModel(userId: string, fromId: string, toId: string): void {
    if (fromId === toId) return;
    (['daily', 'task'] as ChatModelMode[]).forEach((mode) => {
        const saved = readKey(conversationKey(userId, mode, fromId));
        // The model a daily first turn was sent with is already recorded (`pinFirstTurnModel`)
        // and is not replaced by a record left under `new`.
        if (saved && !readKey(conversationKey(userId, mode, toId))) {
            writeKey(conversationKey(userId, mode, toId), saved);
        }
        dropKey(conversationKey(userId, mode, fromId));
    });
}

/**
 * A new daily conversation keeps the model its first turn was sent with — a default leaves
 * no record, and the next turn would otherwise resolve from the last pick. Called when the
 * turn is accepted and the conversation has its real id, with what the send captured (so a
 * page that has moved on to another draft meanwhile still records it); the draft's own
 * record is dropped.
 */
export function pinFirstTurnModel(
    userId: string,
    draftIdentity: string | undefined,
    conversationId: string,
    modelId: string | number,
): void {
    writeKey(conversationKey(userId, 'daily', conversationId), String(modelId));
    if (draftIdentity) dropKey(conversationKey(userId, 'daily', draftRecordId(draftIdentity)));
}

/**
 * Pull the admin-configured default out of `/api/v1/llm/workbench`.
 * `linsight_default_model_id` for task mode, `chat_default_model_id` for daily.
 * For legacy daily chats and panels, recover the original first-visible fallback
 * from this response, not from a possibly stale workstation list.
 */
export function readAdminDefaultModelId(
    workbenchConfig: unknown,
    mode: ChatModelMode,
): string | null {
    const config = workbenchConfig as Record<string, unknown> | undefined;
    const firstVisible = Array.isArray(config?.models) ? config.models[0]?.id : null;
    const raw = mode === 'task' ? config?.linsight_default_model_id : config?.chat_default_model_id ?? firstVisible;
    return typeof raw === 'string' || typeof raw === 'number' ? String(raw) : null;
}

export interface ResolveChatModelInput {
    models: ChatModelOption[];
    mode: ChatModelMode;
    conversationSavedId?: string | null;
    serverModelId?: string | null;
    userSavedId?: string | null;
    adminDefaultId?: string | null;
    /** New daily conversations: the employee / company default model. */
    defaultId?: string | null;
    /** Daily: fall back to the first option instead of the last. */
    firstFallback?: boolean;
}

export interface ResolveChatModelResult {
    target: ChatModelOption | null;
    source: ChatModelSource;
    /** Records that pointed at a model that no longer exists — drop them. */
    staleSources: StorableSource[];
}

const findModel = (models: ChatModelOption[], id: string | number | null | undefined) =>
    id === null || id === undefined || id === ''
        ? undefined
        : models.find((m) => String(m.id) === String(id));

/**
 * Pure resolution — the whole priority chain in one testable function.
 *
 * A stored id that no longer resolves (model removed or disabled by the admin)
 * is reported in `staleSources` so the caller can drop it and let the next layer
 * take over for good, matching the behaviour the per-user memory already had.
 */
export function resolveChatModel({
    models,
    mode,
    conversationSavedId,
    serverModelId,
    userSavedId,
    adminDefaultId,
    defaultId,
    firstFallback,
}: ResolveChatModelInput): ResolveChatModelResult {
    const staleSources: StorableSource[] = [];
    if (!models.length) {
        return { target: null, source: 'none', staleSources };
    }

    const fromConversation = findModel(models, conversationSavedId);
    if (fromConversation) {
        return { target: fromConversation, source: 'conv', staleSources };
    }
    if (conversationSavedId) {
        staleSources.push('conv');
    }

    const fromServer = findModel(models, serverModelId);
    if (fromServer) {
        return { target: fromServer, source: 'server', staleSources };
    }

    // A default the list cannot show falls through to the next layer.
    const fromDefault = findModel(models, defaultId);
    if (fromDefault) {
        return { target: fromDefault, source: 'default', staleSources };
    }

    const fromUser = findModel(models, userSavedId);
    if (fromUser) {
        return { target: fromUser, source: 'user', staleSources };
    }
    if (userSavedId) {
        staleSources.push('user');
    }

    const fromAdmin = findModel(models, adminDefaultId);
    if (fromAdmin) {
        return { target: fromAdmin, source: 'admin', staleSources };
    }

    // Positional fallback: task mode takes the first configured model; daily mode the
    // last one, or the first with `firstFallback`.
    const fallback = mode === 'task' || firstFallback ? models[0] : models[models.length - 1];
    return { target: fallback ?? null, source: 'fallback', staleSources };
}

/** `source` values that represent a deliberate selection rather than a default. */
export const isDeliberateSource = (source: ChatModelSource) =>
    source === 'conv' || source === 'server' || source === 'user';

export interface UseChatModelResolutionParams {
    userId?: string | number | null;
    conversationId: string;
    mode: ChatModelMode;
    models: ChatModelOption[];
    adminDefaultId?: string | null;
    /**
     * New daily conversations: the employee / company default model. Like the admin
     * default it may arrive after the first render; it then replaces an applied default
     * or last pick, never a pick made in this conversation.
     */
    defaultId?: string | null;
    firstFallback?: boolean;
    /**
     * Daily: identifies each new draft (`draftIdentity`), so an explicit "new chat" resolves
     * again instead of keeping what the previous draft under `new` applied.
     */
    draftIdentity?: string;
    /**
     * Task conversations only: the model the last turn executed with, from
     * `linsight_session_version.model`. It arrives after the first render, so it
     * upgrades an already-applied lower-priority answer (never a conversation
     * record, and never a pick the user just made).
     */
    serverModelId?: string | null;
    /** Blocks resolution while upstream config is still loading. */
    ready?: boolean;
    onResolved: (target: ChatModelOption, deliberate: boolean) => void;
}

export interface UseChatModelResolutionResult {
    /** Persist an explicit pick: this conversation, and the user-level default. */
    persistPick: (modelId: string | number, scope?: 'draft') => void;
}

/**
 * Resolves once per (conversation, mode) and applies the answer through
 * `onResolved`. Later renders don't re-apply it, so a user's pick is never
 * clobbered by a re-run. A late server model may upgrade lower-priority answers;
 * a late admin default may replace only the positional fallback.
 */
export function useChatModelResolution({
    userId,
    conversationId,
    mode,
    models,
    adminDefaultId,
    defaultId,
    firstFallback,
    draftIdentity,
    serverModelId,
    ready = true,
    onResolved,
}: UseChatModelResolutionParams): UseChatModelResolutionResult {
    // What is CURRENTLY applied: which (conversation, mode) it belongs to, and
    // which layer it came from. Deliberately not a per-key map — the caller owns
    // a single shared value, so coming back to a conversation must re-apply that
    // conversation's model rather than leave the previous one on screen.
    // `defaultId`: the default model it applied, when `source` is `default`.
    // `modelId`: the model applied.
    const appliedRef = useRef<{ key: string; source: ChatModelSource; modelId?: string; defaultId?: string } | null>(null);
    const onResolvedRef = useRef(onResolved);
    onResolvedRef.current = onResolved;

    const uid = userId === null || userId === undefined ? '' : String(userId);
    // A new daily draft keeps its records under its own identity.
    const recordId = mode === 'daily' && conversationId === 'new' && draftIdentity
        ? draftRecordId(draftIdentity)
        : conversationId;
    const appliedKey = `${uid}:${mode}:${recordId}`;

    useEffect(() => {
        if (!ready || !uid || !models.length) return;

        const applied =
            appliedRef.current?.key === appliedKey ? appliedRef.current.source : undefined;
        // Model options and admin defaults load independently. A positional
        // fallback must yield when the admin default arrives, but explicit
        // user/conversation selections must stay pinned.
        // An applied default follows a change of the default (e.g. saved in settings); any
        // other applied default or last pick yields to a default that arrives late.
        const lateDefault = applied === 'default'
            ? appliedRef.current?.defaultId !== (defaultId ?? undefined)
            : !!defaultId && !!findModel(models, defaultId);
        // Keep the conversation's model across default changes only while it is available.
        const newDaily = mode === 'daily' && conversationId === 'new';
        const withdrawn = mode === 'daily' && appliedRef.current?.modelId && !findModel(models, appliedRef.current.modelId);
        const refreshDraft = newDaily && (applied === 'admin' || applied === 'fallback');
        const conversationSavedId = readConversationModel(uid, mode, recordId);
        const restored = mode === 'daily' && !newDaily && !!findModel(models, conversationSavedId);
        const hasLateUpgrade = restored || !!serverModelId || lateDefault || refreshDraft || (applied === 'fallback' && !!adminDefaultId);
        if (applied && !withdrawn && (applied === 'conv' || applied === 'server' || !hasLateUpgrade)) return;

        const { target, source, staleSources } = resolveChatModel({
            models,
            mode,
            conversationSavedId,
            serverModelId,
            userSavedId: readUserModel(uid, mode),
            adminDefaultId,
            defaultId,
            firstFallback,
        });

        staleSources.forEach((stale) => {
            // A temporary withdrawal must not erase a history pick or the last pick
            // used for the upgrade notice. Both still require catalog membership.
            if (mode === 'daily' && (stale === 'user' || !newDaily)) return;
            dropKey(
                stale === 'conv'
                    ? conversationKey(uid, mode, recordId)
                    : userKey(uid, mode),
            );
        });

        if (!target) return;
        // A late server value that agrees with what is already shown is not a
        // change — record the upgrade but skip the write.
        const alreadyShown = applied !== undefined && applied === source
            && appliedRef.current?.modelId === String(target.id);
        appliedRef.current = {
            key: appliedKey, source, modelId: String(target.id),
            ...(source === 'default' ? { defaultId: String(target.id) } : {}),
        };
        if (alreadyShown) return;
        onResolvedRef.current(target, isDeliberateSource(source));
    }, [ready, uid, appliedKey, conversationId, recordId, mode, models, adminDefaultId, defaultId, firstFallback, serverModelId]);

    const persistPick = useCallback(
        (modelId: string | number, scope?: 'draft') => {
            if (!uid) return;
            writeConversationModel(uid, mode, recordId, modelId);
            // An imported question pins this draft without changing the main chat's last pick.
            if (scope !== 'draft') writeUserModel(uid, mode, modelId);
            // Pin it so the effect above treats this conversation as settled and
            // cannot overwrite the pick with a lower-priority layer.
            appliedRef.current = { key: appliedKey, source: 'conv', modelId: String(modelId) };
        },
        [uid, mode, recordId, appliedKey],
    );

    return { persistPick };
}
