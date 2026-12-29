/**
 * Single source of truth for “where does leaving this app chat session lead”.
 * Keyed by conversation id so intra-app navigations don't leak stale URL params or router state.
 */
export type AppChatReturnTo =
    | '/apps'
    | '/apps/explore'
    | '/square?type=apps'
    | '/c/new';

export function appChatReturnStorageKey(conversationId: string): string {
    return `app-chat-return:${conversationId}`;
}

export function normalizeAppChatReturn(path?: string | null): AppChatReturnTo | null {
    if (!path) return null;
    const normalizedPath = path.trim().replace(/\/+$/, '');
    if (normalizedPath === '/apps' || normalizedPath === '/workspace/apps') return '/apps';
    if (normalizedPath === '/apps/explore' || normalizedPath === '/workspace/apps/explore') return '/apps/explore';
    if (normalizedPath === '/square?type=apps' || normalizedPath === '/workspace/square?type=apps') return '/square?type=apps';
    if (normalizedPath === '/c/new' || normalizedPath === '/workspace/c/new') return '/c/new';
    return null;
}

export function isAllowedAppChatReturn(path?: string | null): path is AppChatReturnTo {
    return normalizeAppChatReturn(path) !== null;
}

export function writeAppChatReturnTo(conversationId: string, returnTo: AppChatReturnTo): void {
    if (!conversationId) return;
    const normalized = normalizeAppChatReturn(returnTo);
    if (!normalized) return;
    try {
        sessionStorage.setItem(appChatReturnStorageKey(conversationId), normalized);
    } catch {
        // ignore quota / private mode
    }
}

export function readAppChatReturnTo(conversationId: string): AppChatReturnTo | null {
    if (!conversationId) return null;
    try {
        const v = sessionStorage.getItem(appChatReturnStorageKey(conversationId));
        return normalizeAppChatReturn(v);
    } catch {
        // ignore
    }
    return null;
}

export function copyAppChatReturnTo(fromConversationId: string, toConversationId: string): void {
    if (!fromConversationId || !toConversationId || fromConversationId === toConversationId) return;
    if (readAppChatReturnTo(toConversationId)) return;
    const from = readAppChatReturnTo(fromConversationId);
    if (from) writeAppChatReturnTo(toConversationId, from);
}
