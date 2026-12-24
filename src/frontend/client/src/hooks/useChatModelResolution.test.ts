import { act, renderHook } from '@testing-library/react';
import {
    moveConversationModel,
    pinFirstTurnModel,
    writeConversationModel,
    readConversationModel,
    readAdminDefaultModelId,
    resolveChatModel,
    useChatModelResolution,
    type ChatModelOption,
} from './useChatModelResolution';

// Mirrors the customer-site shape that started this: two models configured, the
// weaker one first in admin order.
const MODELS: ChatModelOption[] = [
    { id: '3', displayName: 'Qwen3-Next-80B-A3B-Instruct' },
    { id: '6', displayName: 'DeepSeek-V4-Flash' },
];

describe('resolveChatModel — priority chain', () => {
    it('prefers the conversation record over everything else', () => {
        const { target, source } = resolveChatModel({
            models: MODELS,
            mode: 'task',
            conversationSavedId: '6',
            serverModelId: '3',
            userSavedId: '3',
            adminDefaultId: '3',
        });
        expect(target?.id).toBe('6');
        expect(source).toBe('conv');
    });

    // The cross-device case: this browser has no record for the conversation, so
    // the model the last turn actually executed with wins over the user's last
    // pick anywhere.
    it('falls back to the server value before the user record', () => {
        const { target, source } = resolveChatModel({
            models: MODELS,
            mode: 'task',
            serverModelId: '3',
            userSavedId: '6',
            adminDefaultId: '6',
        });
        expect(target?.id).toBe('3');
        expect(source).toBe('server');
    });

    // This layer is what makes a brand-new conversation inherit the last pick.
    it('uses the user record when there is no conversation or server value', () => {
        const { target, source } = resolveChatModel({
            models: MODELS,
            mode: 'daily',
            userSavedId: '3',
            adminDefaultId: '6',
        });
        expect(target?.id).toBe('3');
        expect(source).toBe('user');
    });

    it('uses the admin default when nothing was ever picked', () => {
        const { target, source } = resolveChatModel({
            models: MODELS,
            mode: 'daily',
            adminDefaultId: '6',
        });
        expect(target?.id).toBe('6');
        expect(source).toBe('admin');
    });

    // Regression guard for the customer site, where linsight_default_model_id is
    // null: task mode must keep landing on the FIRST configured model and daily
    // mode on the last one — the pre-existing behaviour this change preserves.
    it('falls back positionally per mode when the admin default is unset', () => {
        expect(resolveChatModel({ models: MODELS, mode: 'task' })).toMatchObject({
            target: MODELS[0],
            source: 'fallback',
        });
        expect(resolveChatModel({ models: MODELS, mode: 'daily' })).toMatchObject({
            target: MODELS[1],
            source: 'fallback',
        });
    });

    it('returns nothing when no models are configured', () => {
        expect(resolveChatModel({ models: [], mode: 'daily', userSavedId: '3' })).toEqual({
            target: null,
            source: 'none',
            staleSources: [],
        });
    });
});

describe('resolveChatModel — stale records', () => {
    // A model the admin removed or disabled must not pin the picker forever: the
    // record is reported so the caller drops it and the next layer takes over.
    it('reports an unresolvable conversation record and moves on', () => {
        const { target, source, staleSources } = resolveChatModel({
            models: MODELS,
            mode: 'daily',
            conversationSavedId: '999',
            userSavedId: '6',
        });
        expect(target?.id).toBe('6');
        expect(source).toBe('user');
        expect(staleSources).toEqual(['conv']);
    });

    it('reports both records when neither resolves', () => {
        const { target, source, staleSources } = resolveChatModel({
            models: MODELS,
            mode: 'daily',
            conversationSavedId: '999',
            userSavedId: '998',
            adminDefaultId: '3',
        });
        expect(target?.id).toBe('3');
        expect(source).toBe('admin');
        expect(staleSources).toEqual(['conv', 'user']);
    });

    // An unresolvable SERVER value is not a stored record — nothing to clean up.
    it('never reports the server value as stale', () => {
        const { source, staleSources } = resolveChatModel({
            models: MODELS,
            mode: 'task',
            serverModelId: '999',
            userSavedId: '6',
        });
        expect(source).toBe('user');
        expect(staleSources).toEqual([]);
    });

    it('treats an empty-string id as absent rather than as a lookup', () => {
        const { source } = resolveChatModel({
            models: MODELS,
            mode: 'daily',
            conversationSavedId: '',
            userSavedId: '6',
        });
        expect(source).toBe('user');
    });
});

describe('readAdminDefaultModelId', () => {
    it('reads the per-mode key and stringifies numeric ids', () => {
        const cfg = { linsight_default_model_id: 3, chat_default_model_id: '6' };
        expect(readAdminDefaultModelId(cfg, 'task')).toBe('3');
        expect(readAdminDefaultModelId(cfg, 'daily')).toBe('6');
    });

    // The customer site has linsight_default_model_id: null.
    it('returns null for an unset default or a missing config', () => {
        expect(readAdminDefaultModelId({ linsight_default_model_id: null }, 'task')).toBeNull();
        expect(readAdminDefaultModelId(undefined, 'daily')).toBeNull();
    });
});

describe('useChatModelResolution — applying across conversations', () => {
    const uid = '42';
    const keyFor = (mode: string, convId: string) => `bs:${uid}:convModel:${mode}:${convId}`;

    beforeEach(() => {
        localStorage.clear();
    });

    const renderFor = (conversationId: string, onResolved: jest.Mock) =>
        renderHook(
            ({ convId }: { convId: string }) =>
                useChatModelResolution({
                    userId: uid,
                    conversationId: convId,
                    mode: 'daily',
                    models: MODELS,
                    onResolved,
                }),
            { initialProps: { convId: conversationId } },
        );

    it('applies each conversation its own model when navigating between them', () => {
        localStorage.setItem(keyFor('daily', 'A'), '3');
        localStorage.setItem(keyFor('daily', 'B'), '6');
        const onResolved = jest.fn();

        const { rerender } = renderFor('A', onResolved);
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[0], true);

        rerender({ convId: 'B' });
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[1], true);

        // Regression: the caller holds ONE shared value, so coming back to A has
        // to re-apply A's model instead of leaving B's on screen.
        rerender({ convId: 'A' });
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[0], true);
    });

    it('does not re-apply while staying in the same conversation', () => {
        localStorage.setItem(keyFor('daily', 'A'), '3');
        const onResolved = jest.fn();

        const { rerender } = renderFor('A', onResolved);
        rerender({ convId: 'A' });
        rerender({ convId: 'A' });
        expect(onResolved).toHaveBeenCalledTimes(1);
    });

    it('persistPick records the conversation and the user-level default', () => {
        const onResolved = jest.fn();
        const { result } = renderFor('A', onResolved);

        act(() => result.current.persistPick('6'));

        expect(localStorage.getItem(keyFor('daily', 'A'))).toBe('6');
        // The user-level record is what the next NEW conversation inherits.
        expect(localStorage.getItem(`bs:${uid}:chatModel`)).toBe('6');
    });

    it('moveConversationModel carries a `new` draft onto the real id', () => {
        localStorage.setItem(keyFor('task', 'new'), '3');
        moveConversationModel(uid, 'new', 'real-id');

        expect(localStorage.getItem(keyFor('task', 'real-id'))).toBe('3');
        expect(localStorage.getItem(keyFor('task', 'new'))).toBeNull();
    });
});

describe('late admin default loading', () => {
    beforeEach(() => localStorage.clear());

    it.each(['daily', 'task'] as const)('upgrades a %s fallback when the configured default arrives', (mode) => {
        const onResolved = jest.fn();
        const fallback = mode === 'daily' ? MODELS[1] : MODELS[0];
        const configured = mode === 'daily' ? MODELS[0] : MODELS[1];
        const { rerender } = renderHook(({ admin }: { admin: string | null }) => useChatModelResolution({
            userId: 'new-user', conversationId: 'new', mode, models: MODELS,
            adminDefaultId: admin, onResolved,
        }), { initialProps: { admin: null as string | null } });
        expect(onResolved).toHaveBeenLastCalledWith(fallback, false);
        rerender({ admin: String(configured.id) });
        expect(onResolved).toHaveBeenLastCalledWith(configured, false);
        expect(onResolved).toHaveBeenCalledTimes(2);
        expect(localStorage.getItem('bs:new-user:chatModel')).toBeNull();
    });

    it('does not overwrite a manual pick while the admin config was loading', () => {
        const onResolved = jest.fn();
        const { result, rerender } = renderHook(({ admin }: { admin: string | null }) => useChatModelResolution({
            userId: 'new-user', conversationId: 'new', mode: 'daily', models: MODELS,
            adminDefaultId: admin, onResolved,
        }), { initialProps: { admin: null as string | null } });
        act(() => result.current.persistPick('6'));
        rerender({ admin: '3' });
        expect(onResolved).toHaveBeenCalledTimes(1);
        expect(localStorage.getItem('bs:new-user:convModel:daily:new')).toBe('6');
    });

    it('keeps an existing user preference above the later admin default', () => {
        localStorage.setItem('bs:existing-user:chatModel', '6');
        const onResolved = jest.fn();
        const { rerender } = renderHook(({ admin }: { admin: string | null }) => useChatModelResolution({
            userId: 'existing-user', conversationId: 'new', mode: 'daily', models: MODELS,
            adminDefaultId: admin, onResolved,
        }), { initialProps: { admin: null as string | null } });
        rerender({ admin: '3' });
        expect(onResolved).toHaveBeenCalledTimes(1);
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[1], true);
    });
});

// Default model feature (features/v3.2.0-alpha1/002-default-model): AC-19, AC-20.
describe('default model for new daily conversations', () => {
    beforeEach(() => { localStorage.clear(); });

    it('puts the employee / company default above the last pick, below a pick in the conversation', () => {
        expect(resolveChatModel({ models: MODELS, mode: 'daily', userSavedId: '3', defaultId: '6' }))
            .toMatchObject({ target: MODELS[1], source: 'default' });
        expect(resolveChatModel({ models: MODELS, mode: 'daily', conversationSavedId: '3', defaultId: '6' }).target).toBe(MODELS[0]);
    });

    it('falls through a default the list cannot show, and to the first model under the new rule', () => {
        expect(resolveChatModel({ models: MODELS, mode: 'daily', userSavedId: '3', defaultId: '9' }).target).toBe(MODELS[0]);
        expect(resolveChatModel({ models: MODELS, mode: 'daily', firstFallback: true }).target).toBe(MODELS[0]);
        expect(resolveChatModel({ models: MODELS, mode: 'daily' }).target).toBe(MODELS[1]);
    });

    it('applies a default arriving late over the last pick, but never over a pick made in the conversation', () => {
        localStorage.setItem('bs:u1:chatModel', '3');
        const onResolved = jest.fn();
        const { result, rerender } = renderHook(({ defaultId }: { defaultId: string | null }) => useChatModelResolution({
            userId: 'u1', conversationId: 'new', mode: 'daily', models: MODELS, adminDefaultId: null, defaultId, onResolved,
        }), { initialProps: { defaultId: null as string | null } });
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[0], true);
        rerender({ defaultId: '6' });
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[1], false);
        act(() => result.current.persistPick('3'));
        rerender({ defaultId: '6' });
        expect(onResolved).toHaveBeenCalledTimes(2);
        // A pick in a conversation changes the last pick, not the default (AC-20).
        expect(localStorage.getItem('bs:u1:chatModel')).toBe('3');
    });
});

// Codex review (minimal plan, P1-2): a changed default reaches the next new chat, and an
// applied default follows the change; a pick in the draft is kept.
describe('default model changes between new chats', () => {
    beforeEach(() => { localStorage.clear(); });
    function draft(initial: { draftIdentity: string; defaultId: string | null }) {
        const onResolved = jest.fn();
        const hook = renderHook((props: { draftIdentity: string; defaultId: string | null }) => useChatModelResolution({
            userId: 'u1', conversationId: 'new', mode: 'daily', models: MODELS, adminDefaultId: null, onResolved, ...props,
        }), { initialProps: initial });
        return { ...hook, onResolved };
    }

    it('resolves each new chat afresh', () => {
        localStorage.setItem('bs:u1:chatModel', '3');
        const { rerender, onResolved } = draft({ draftIdentity: 'a', defaultId: '6' });
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[1], false);
        rerender({ draftIdentity: 'b', defaultId: null }); // saved "Not set" meanwhile
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[0], true);
    });

    it('lets an applied default follow a change in the same draft, but not override a pick', () => {
        localStorage.setItem('bs:u1:chatModel', '3');
        const { result, rerender, onResolved } = draft({ draftIdentity: 'a', defaultId: '6' });
        rerender({ draftIdentity: 'a', defaultId: '3' });
        expect(onResolved).toHaveBeenLastCalledWith(MODELS[0], false);
        act(() => result.current.persistPick('6'));
        rerender({ draftIdentity: 'a', defaultId: null });
        expect(onResolved).toHaveBeenCalledTimes(2);
    });
});

// Codex review (minimal plan, second pass): the first turn's model, per draft.
describe('first turn of a new daily conversation', () => {
    beforeEach(() => { localStorage.clear(); sessionStorage.clear(); });
    const resolve = (conversationId: string, draftIdentity?: string) => {
        const onResolved = jest.fn();
        const hook = renderHook(() => useChatModelResolution({
            userId: 'u1', conversationId, mode: 'daily', models: MODELS, adminDefaultId: null, defaultId: conversationId === 'new' ? '6' : null,
            draftIdentity, onResolved,
        }));
        return { ...hook, onResolved };
    };

    it('keeps a pick in one draft out of every other draft', () => {
        localStorage.setItem('bs:u1:chatModel', '3');
        const a = resolve('new', 'a');
        act(() => a.result.current.persistPick('3'));
        expect(sessionStorage.getItem('bs:u1:convModel:daily:new:a')).toBe('3');
        expect(localStorage.getItem('bs:u1:convModel:daily:new')).toBeNull();
        const b = resolve('new', 'b');
        expect(b.onResolved).toHaveBeenLastCalledWith(MODELS[1], false); // b's default, not a's pick
    });

    it('records the model the turn was sent with, and the next turn keeps it', () => {
        localStorage.setItem('bs:u1:chatModel', '3');
        writeConversationModel('u1', 'daily', 'new', '3'); // left under `new` by an older version
        pinFirstTurnModel('u1', 'a', 'real-1', '6');
        moveConversationModel('u1', 'new', 'real-1');
        expect(localStorage.getItem('bs:u1:convModel:daily:real-1')).toBe('6');
        expect(resolve('real-1').onResolved).toHaveBeenLastCalledWith(MODELS[1], true);
    });

    it('keeps the record in memory when the browser storage is full', () => {
        localStorage.setItem('bs:u1:chatModel', '3');
        const setItem = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new DOMException('full', 'QuotaExceededError');
        });
        try {
            pinFirstTurnModel('u1', 'a', 'real-2', '6');
            expect(localStorage.getItem('bs:u1:convModel:daily:real-2')).toBeNull();
            expect(resolve('real-2').onResolved).toHaveBeenLastCalledWith(MODELS[1], true);
        } finally {
            setItem.mockRestore();
        }
    });
});

// Codex review (minimal plan, third pass, P1-2): memory is only a fallback for a failed write.
describe('conversation records across tabs', () => {
    beforeEach(() => { localStorage.clear(); sessionStorage.clear(); });

    it('reads what another tab stored after this page wrote the same record', () => {
        writeConversationModel('u1', 'daily', 'c-tab', '3');
        localStorage.setItem('bs:u1:convModel:daily:c-tab', '6'); // the other tab's pick
        expect(readConversationModel('u1', 'daily', 'c-tab')).toBe('6');
    });

    it('drops a record held after a failed write once another tab stores one', () => {
        const setItem = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
            throw new DOMException('full', 'QuotaExceededError');
        });
        try {
            writeConversationModel('u1', 'daily', 'c-full', '3');
        } finally {
            setItem.mockRestore();
        }
        expect(readConversationModel('u1', 'daily', 'c-full')).toBe('3');
        localStorage.setItem('bs:u1:convModel:daily:c-full', '6');
        window.dispatchEvent(new StorageEvent('storage', { key: 'bs:u1:convModel:daily:c-full', newValue: '6' }));
        expect(readConversationModel('u1', 'daily', 'c-full')).toBe('6');
    });
});
