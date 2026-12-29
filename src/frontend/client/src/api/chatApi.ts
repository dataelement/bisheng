// @ts-strict-ignore
import { dailyFailureMetadata, type FailureInfo } from '~/utils/failureInfo';
import { getCitationAccessScope } from './citationScope';
import { hydrateStreamChatCitations } from './hydrateStreamChatCitations';
/**
 * Direct API calls for the AI chat system.
 */
import { isApiError, normalizeApiError } from "@bisheng/api-client";
import { readCitationFailure } from "~/api/citationFailure";
import type { MemoryFlags } from "~/api/memory";
import { nativeWorkspacePath } from './nativeWorkspace';
import http from "~/api/request";
import { runRowMarks } from "~/hooks/unifiedRun";
import { normalizeHistoryMediaFiles } from "~/utils/mediaAttachmentUtils";
import { getShareTokenFromPath } from "~/utils/shareToken";
import type { SentComposerReference } from "~/components/Chat/Input/composerReferences";

// --- Endpoints ---
const API = {
    messages: (conversationId: string) =>
        `/api/v1/workstation/messages/${conversationId}`,
    // v2.5: native Agent-mode history (ChatResponse shape, legacy sibling
    // branches pre-collapsed server-side).
    agentMessages: (conversationId: string) =>
        `/api/v1/workstation/messages/${conversationId}/agent`,
    sessionInfo: (conversationId: string) =>
        `/api/v1/chat/info?chat_id=${encodeURIComponent(conversationId)}`,
    // Links handed out at upload time expire; ask for a fresh one at render.
    attachmentUrl: (conversationId: string, fileId: string) =>
        `/api/v1/chat/${conversationId}/files/${fileId}/url`,
    abortChat: () => `/api/v1/workstation/chat/completions/abort`,
    deleteConversation: (id: string) => `/api/v1/chat/${id}`,
    bsConfig: () => `/api/v1/workstation/config`,
    citationDetail: (citationId: string) =>
        `/api/v1/citations/${encodeURIComponent(citationId)}`,
    citationResolve: () => `/api/v1/citations/resolve`,
};

// --- Types ---
// F004: run event types of the unified runtime live with the run store.
export type {
    RunEvent, RunEventType, RunEventDataMap, RunPlanItem, PlanItemStatus, RunTextData, RunToolCallData, RunAskUserData,
    RunAskUserQuestion, RunAskUserAnsweredData, RunSteerData, RunFileData, RunQueuedData, RunFailedData, RunResyncData,
    RunSendResult,
} from '~/store/runStore';
export { getRunEventsUrl, sendRunMessage, stopConversationRun } from './runApi';
export type { ChatCitation, ChatCitationItem } from '@bisheng/chat/citations';
import type { ChatCitation } from '@bisheng/chat/citations';

function citationCacheKey(id: string, scope = getCitationAccessScope()) { return JSON.stringify([scope,id]); }
const citationDetailMemoryCache: Record<string, ChatCitation> = {};
const citationResolveRequestCache: Record<string, Promise<ChatCitation[]>> = {};

function isRagCitationDetail(detail?: ChatCitation | null) {
    const normalizedType = detail?.type?.toLowerCase();
    return normalizedType !== "web" && normalizedType !== "websearch";
}

function hasCitationDocumentUrl(detail?: ChatCitation | null) {
    return !!detail?.sourcePayload?.downloadUrl;
}

function canUseCachedCitationDetail(detail?: ChatCitation | null) {
    return !!detail && (!isRagCitationDetail(detail) || hasCitationDocumentUrl(detail));
}

// v2.5 Agent-mode tool call shape (server emits these in agent_tool_call SSE events
// and persists an array of them inside agent_answer messages).
export type AgentToolType = "tool" | "knowledge" | "web" | string;

export interface AgentToolCall {
    tool_call_id: string;
    tool_name: string;
    display_name?: string;
    tool_type?: AgentToolType;
    args?: Record<string, any>;
    results?: any;
    error?: string | null;
    failure_info?: FailureInfo;
    /** True while the backend is still running this tool (no `end` event seen yet). */
    inflight?: boolean;
    /** Epoch ms when the start event arrived; lets the UI compute a live duration. */
    started_at?: number;
    /** Epoch ms when the end event arrived. Used for wall-clock group span on reload. */
    ended_at?: number;
    /** Final duration; backend or frontend may stamp it. */
    duration_ms?: number;
}

// Unified ordered event — one per thinking segment or tool call in arrival order.
// Replaces the old parallel arrays (thinking_segments + tool_calls +
// after_segment/segment_idx cross-references).
export type AgentEvent =
    | {
          type: "thinking";
          content: string;
          /** Epoch ms when the first delta arrived. */
          started_at?: number;
          /** Epoch ms when the `agent_thinking/end` event arrived. */
          ended_at?: number;
          /** Final duration; absent while the segment is still streaming. */
          duration_ms?: number;
      }
    | ({ type: "tool_call" } & AgentToolCall)
    | {
          type: "text";
          content: string;
      };

export interface ChatMessage {
    messageId: string;
    parentMessageId: string;
    conversationId: string;
    sender: "user" | "assistant" | string;
    user_id?: string | number | null;
    user_name?: string | null;
    text: string;
    clientTimestamp?: string;
    content?: ContentPart[];
    error?: boolean;
    /** backend status_code on an errored assistant row — lets the UI show the calm
        ServiceBusyNotice + Retry for transient codes (rate limit / busy) vs the red
        error bubble for terminal ones. */
    errorCode?: number;
    /** Human-readable failure copy for an errored assistant row. Kept apart from
        `text` so a stream that failed *after* emitting an answer keeps that answer
        renderable — overwriting `text` would destroy it. */
    errorText?: string;
    /** stable failure classification from the backend (`data.error_type` on the SSE
        error envelope) — picks the card's title/explanation/hint copy. */
    errorType?: string;
    /** raw upstream text (provider message, parser error, offending filename) kept
        behind the card's "view details" disclosure. */
    errorDetail?: string;
    /** support reference when the failure has no dependency failure_id */
    referenceId?: string;
    failureInfo?: FailureInfo;
    unfinished?: boolean;
    isCreatedByUser?: boolean;
    createdAt?: string;
    children?: ChatMessage[];
    depth?: number;
    siblingIndex?: number;
    flow_name?: string;
    // Web search results
    searchResult?: SearchWebItem[];
    // Reference sources
    references?: ReferenceSource[];
    /** References shown inline in the user's prompt, at UTF-16 offsets. */
    composerReferences?: SentComposerReference[];
    citations?: ChatCitation[] | null;
    files?: any[];
    /** Persisted 点赞/点踩 verdict on this answer row: 0 none / 1 up / 2 down.
        Seeds the feedback buttons' highlight on history reload. */
    liked?: number;
    // --- v2.5 Agent-mode native fields ---
    /** One of question / agent_answer / agent_thinking / agent_tool_call / task / legacy answer. */
    category?: string;
    /**
     * F035 Track J: for `category==='task'` bot rows, points at the linsight
     * session_version holding the execution detail (tasks/sop/steps/files). The
     * inline task bubble lazy-loads the rich panel by this id.
     */
    linsightSessionVersionId?: string;
    /**
     * Ordered log of thinking segments + tool calls, in arrival order.
     * This is the primary source for agent-native rendering. Historical
     * rows written before this field existed are reconstructed from their
     * legacy fields in `mapAgentResponseItem`.
     */
    events?: AgentEvent[];
    /** F132: memory notice / attribution flags of this answer (owner only). */
    memory?: MemoryFlags;
    /**
     * F004: set on the local answer row that mirrors a run of the unified
     * runtime. `''` while the send is still waiting for its run id. Never set
     * on a row loaded from history.
     */
    liveRunId?: string;
    /** F004: the user stopped the run of this answer; shown as "stopped", not as a failure. */
    stopped?: boolean;
    /** F004: inbox id of a user message sent into a run (key of its "queued" mark). */
    steerMessageId?: string;
    /** F004: with `steerMessageId` on a history row: the run has not read the message yet. */
    steerQueued?: boolean;
    /**
     * F004: a history row of a message that answered a question of a run. Not
     * listed: the run's answer row shows the question with this answer.
     */
    answersQuestion?: boolean;
}

export interface ContentPart {
    type: string;
    [key: string]: any;
}

export interface SearchWebItem {
    url: string;
    title: string;
    snippet: string;
}

export interface ReferenceSource {
    title: string;
    url?: string;
    content?: string;
}

export interface BsConfig {
    models: Array<{
        key: string;
        id: string;
        name: string;
        displayName: string;
    }>;
    voiceInput: { enabled: boolean; model: string };
    webSearch: { enabled: boolean };
    knowledgeBase: { enabled: boolean; prompt: string };
    fileUpload: { enabled: boolean; prompt: string };
    inputPlaceholder?: string;
    [key: string]: any;
}

// --- API Functions ---

/** Fetch messages for a conversation. When rendered from /share/:token the
 *  caller must pass shareToken so the backend auth middleware lets the
 *  anonymous request through. */
export async function getMessages(
    conversationId: string,
    shareToken?: string
): Promise<ChatMessage[]> {
    if (!conversationId || conversationId === "new") {
        return [];
    }
    const headers = shareToken ? { 'share-token': shareToken } : undefined;
    const res = await http.get(API.messages(conversationId), headers ? { headers } : undefined);
    return res?.data ?? res ?? [];
}

/**
 * v2.5: Fetch messages in native Agent-mode shape (ChatResponse).
 * - Legacy regenerate sibling branches are pre-collapsed server-side.
 * - Each row already has `category`, and agent_answer rows come with the
 *   structured JSON payload split into `message` { msg, reasoning_content,
 *   tool_calls[], steps[] } on the response.
 *
 * Response items look like:
 *   { message_id, category, type, message: {...}, is_bot, chat_id, ... }
 *
 * Mapped to ChatMessage here so the renderer doesn't have to branch on the
 * server shape.
 */
export async function getAgentMessages(
    conversationId: string,
    shareToken?: string,
): Promise<ChatMessage[]> {
    if (!conversationId || conversationId === "new") {
        return [];
    }
    // Mirror getMessages: anonymous share-page reads must carry share-token so
    // the backend's tenant/auth middleware lets the request through.
    const headers = shareToken ? { 'share-token': shareToken } : undefined;
    const res = await http.get(API.agentMessages(conversationId), headers ? { headers } : undefined);
    const rows: any[] = res?.data ?? res ?? [];
    // Linear agent history has no persisted parent IDs. Rebuild the links the
    // retry action uses to find the original question after a history reload.
    let previousMessageId = "";
    let questionMessageId = "";
    return rows
        .map(mapAgentResponseItem)
        // An answer to a question of a run is shown inside that run's answer row.
        .filter((message) => !message.answersQuestion)
        .map((message) => {
            message.parentMessageId = message.isCreatedByUser ? previousMessageId : questionMessageId;
            if (message.isCreatedByUser) questionMessageId = message.messageId;
            previousMessageId = message.messageId;
            return message;
        });
}

/**
 * Read a conversation's stored name.
 *
 * The history endpoints return messages only, so opening an existing
 * conversation by URL (deep link or share link) left the header on the
 * "New Chat" fallback while the sidebar showed the real name.
 */
export async function getSessionName(
    conversationId: string,
    shareToken?: string,
): Promise<string> {
    if (!conversationId || conversationId === "new") {
        return "";
    }
    const headers = shareToken ? { 'share-token': shareToken } : undefined;
    const res = await http.get(API.sessionInfo(conversationId), headers ? { headers } : undefined);
    return res?.data?.name ?? "";
}

function mapAgentResponseItem(row: any): ChatMessage {
    const category: string = row.category;
    const raw = row.message;
    const base: ChatMessage = {
        messageId: String(row.message_id ?? ""),
        parentMessageId: "",
        conversationId: row.chat_id ?? "",
        sender: row.is_bot ? "assistant" : "user",
        user_id: row.user_id,
        user_name: row.user_name,
        text: "",
        isCreatedByUser: !row.is_bot,
        createdAt: row.create_time,
        category,
        files: normalizeHistoryMediaFiles(Array.isArray(row.files) ? row.files : []),
        citations: Array.isArray(row.citations) ? row.citations : null,
        liked: row.liked,
    };

    let failureExtra = row.extra;
    if (typeof failureExtra === 'string') {
        try { failureExtra = JSON.parse(failureExtra); } catch { failureExtra = undefined; }
    }
    if (failureExtra?.error) {
        base.error = true;
        base.errorCode = failureExtra.error_code;
        base.errorText = failureExtra.error_msg;
        Object.assign(base, dailyFailureMetadata(failureExtra));
    }
    Object.assign(base, runRowMarks(failureExtra));
    if (category === "question" && raw && typeof raw === "object") {
        base.text = raw.query ?? "";
        if (Array.isArray(raw.composer_references)) {
            base.composerReferences = raw.composer_references.filter(
                (reference: SentComposerReference | null) => reference
                    && (reference.kind === "skill" || reference.kind === "tool" || reference.kind === "space")
                    && (reference.is_tag === undefined || (reference.kind === "space" && reference.is_tag === true))
                    && typeof reference.label === "string"
                    && Number.isInteger(reference.offset)
                    && reference.offset >= 0
                    && reference.offset <= base.text.length,
            );
        }
        if (!base.files?.length && Array.isArray(raw.files)) {
            base.files = normalizeHistoryMediaFiles(raw.files);
        }
        return base;
    }

    if (category === "agent_answer" && raw && typeof raw === "object") {
        base.text = raw.msg ?? "";
        // Backend always normalises agent_answer rows to {msg, events}, even
        // for older DB shapes (`chat_helpers._normalise_agent_message_content`).
        base.events = Array.isArray(raw.events) ? (raw.events as AgentEvent[]) : [];
        return base;
    }

    // F035 Track J: task turn — bot row carrying the final answer text plus a
    // pointer to the linsight execution detail. The inline task bubble renders
    // a rich panel lazy-loaded by linsightSessionVersionId; `text` is the
    // answer fallback shown if the panel can't hydrate.
    if (category === "task") {
        base.text = typeof raw === "string" ? raw : (raw?.msg ?? raw?.answer ?? "");
        const extra = failureExtra;
        base.linsightSessionVersionId =
            row.linsightSessionVersionId
            ?? row.linsight_session_version_id
            ?? extra?.linsight_session_version_id
            ?? "";
        return base;
    }

    // Fallback — unknown categories land as plain text.
    base.text = typeof raw === "string" ? raw : JSON.stringify(raw ?? "");
    return base;
}

/** Abort an active SSE stream */
export async function abortChat(abortKey: string): Promise<void> {
    await http.post(API.abortChat(), {
        abortKey,
        endpoint: "custom",
    });
}

/** Delete a conversation */
export async function deleteConversation(
    conversationId: string
): Promise<void> {
    await http.delete(API.deleteConversation(conversationId));
}

/** F054/F062: why a requested citation came back without a payload. */
export type CitationUnresolvedReason = "forbidden" | "expired";

const citationReasonCache: Record<string, CitationUnresolvedReason> = {};

export function getCitationUnresolvedReason(citationId: string): CitationUnresolvedReason | undefined {
    return citationReasonCache[citationCacheKey(citationId)];
}

function citationReasonFromPayload(value: unknown): CitationUnresolvedReason {
    const payload = readCitationFailure(value);
    const reason = payload.data?.reason ?? payload.reason;
    if (reason === "expired") {
        return "expired";
    }
    return "forbidden";
}

function throwCitationResolveError(citationId: string, payload: unknown, cause: unknown = payload, scope = getCitationAccessScope()): never {
    const reason = citationReasonFromPayload(payload);
    citationReasonCache[citationCacheKey(citationId, scope)] = reason;
    const error = normalizeApiError(cause, { message: reason === "expired" ? "citation expired" : "citation forbidden", envelope: payload });
    throw Object.assign(error, { citationForbidden: reason !== "expired", citationExpired: reason === "expired" });
}

function citationShareHeaders(): { headers: { "share-token": string } } | undefined {
    // Share-page reads of a workflow conversation carry the token so a
    // recipient can open that chat's temporary-knowledge-base sources.
    const token = getShareTokenFromPath();
    return token ? { headers: { "share-token": token } } : undefined;
}

export async function getCitationDetail(citationId: string): Promise<ChatCitation> {
    const scope = getCitationAccessScope();
    if (canUseCachedCitationDetail(citationDetailMemoryCache[citationCacheKey(citationId, scope)])) {
        return citationDetailMemoryCache[citationCacheKey(citationId, scope)];
    }

    try {
        const res = await http.get<ChatCitation & { status_code?: number; data?: ChatCitation & { status_code?: number } }>(API.citationDetail(citationId), citationShareHeaders());
        // 404 = not found, no permission, or the temp object is gone. Read `reason`
        // so expired and forbidden stay distinct (F054/F062).
        if (res?.status_code === 404 || res?.data?.status_code === 404) {
            throwCitationResolveError(citationId, res, res, scope);
        }
        const detail = res?.data ?? res;
        if (detail?.citationId) {
            citationDetailMemoryCache[citationCacheKey(detail.citationId, scope)] = detail;
            delete citationReasonCache[citationCacheKey(detail.citationId, scope)];
        }
        citationDetailMemoryCache[citationCacheKey(citationId, scope)] = detail;
        return detail;
    } catch (error: unknown) {
        const failure = readCitationFailure(error);
        if (failure.citationForbidden || failure.citationExpired) {
            throw error;
        }
        const status = failure.status_code || failure.response?.data?.status_code;
        if (status === 404) {
            throwCitationResolveError(citationId, isApiError(error) ? error : error?.response?.data ?? error, error, scope);
        }
        throw error;
    }
}

export async function resolveCitationDetails(citationIds: string[]): Promise<ChatCitation[]> {
    const scope = getCitationAccessScope();
    const uniqueCitationIds = Array.from(new Set(
        citationIds.filter((citationId) => citationId && !citationId.startsWith("citation:")),
    )).filter((citationId) => !canUseCachedCitationDetail(citationDetailMemoryCache[citationCacheKey(citationId, scope)]));

    if (!uniqueCitationIds.length) {
        return citationIds
            .map((citationId) => citationDetailMemoryCache[citationCacheKey(citationId, scope)])
            .filter(Boolean);
    }

    const requestKey = citationCacheKey(uniqueCitationIds.slice().sort().join("|"), scope);
    if (!citationResolveRequestCache[requestKey]) {
        const shareHeaders = citationShareHeaders();
        citationResolveRequestCache[requestKey] = http.post(
            API.citationResolve(),
            { citationIds: uniqueCitationIds },
            shareHeaders
                ? { headers: { "Content-Type": "application/json", ...shareHeaders.headers } }
                : undefined,
        ).then((res) => {
            const payload = res?.data ?? res;
            const items = Array.isArray(payload?.items)
                ? payload.items
                : Array.isArray(payload)
                    ? payload
                    : [];
            items.forEach((detail) => {
                if (detail?.citationId) {
                    citationDetailMemoryCache[citationCacheKey(detail.citationId, scope)] = detail;
                    delete citationReasonCache[citationCacheKey(detail.citationId, scope)];
                }
            });
            const unresolved = Array.isArray(payload?.unresolved) ? payload.unresolved : [];
            unresolved.forEach((entry) => {
                if (entry?.citationId && entry?.reason) {
                    citationReasonCache[citationCacheKey(entry.citationId, scope)] = entry.reason;
                }
            });
            return items;
        }).finally(() => {
            delete citationResolveRequestCache[requestKey];
        });
    }

    const resolvedItems = await citationResolveRequestCache[requestKey];
    return citationIds
        .map((citationId) => citationDetailMemoryCache[citationCacheKey(citationId, scope)])
        .filter(Boolean)
        .concat(resolvedItems.filter((detail) => detail?.citationId && !citationIds.includes(detail.citationId)));
}

/** Get the full SSE URL for channel article chat */
export function getChannelSSEUrl(): string {
    const base = (nativeWorkspacePath ?? import.meta.env.BASE_URL)?.replace(/\/$/, "") || "";
    return `${base}/api/v1/channel/chat/completions`;
}

/** Fetch platform config (models, features, etc.) */
export async function getBsConfig(): Promise<BsConfig> {
    const res = await http.get(API.bsConfig());
    return res?.data ?? res;
}

/** Build a message tree from a flat message array */
export function buildMessageTree(messages: ChatMessage[]): ChatMessage[] {
    if (!messages || messages.length === 0) return [];

    const map: Record<string, ChatMessage & { children: ChatMessage[] }> = {};
    const roots: ChatMessage[] = [];
    const childrenCount: Record<string, number> = {};

    messages.forEach((msg) => {
        const parentId = msg.parentMessageId ?? "";
        childrenCount[parentId] = (childrenCount[parentId] || 0) + 1;

        const extended = {
            ...msg,
            children: [],
            depth: 0,
            siblingIndex: childrenCount[parentId] - 1,
        };
        map[msg.messageId] = extended;

        const parent = map[parentId];
        if (parent) {
            parent.children.push(extended);
            extended.depth = parent.depth! + 1;
        } else {
            roots.push(extended);
        }
    });

    return roots;
}

// --- Channel Article Chat API Functions ---

/** Fetch channel article chat history (returns ChatMessage-compatible objects) */
export async function getChannelChatHistory(
    articleDocId: string
): Promise<ChatMessage[]> {
    if (!articleDocId) return [];
    const res = await http.get(`/api/v1/channel/chat/messages/${articleDocId}`);
    const items: StreamHistoryItem[] = res?.data ?? [];
    // Channel API returns oldest-first, no need to reverse
    return hydrateStreamChatCitations(items.map(parseStreamHistoryItem), resolveCitationDetails);
}

/** Clear channel article chat history */
export async function clearChannelChat(articleDocId: string): Promise<void> {
    await http.delete(`/api/v1/channel/chat/messages/${articleDocId}`);
}

// =====================================================================
// Shared Stream-Format Types & Parser
// (Used by channel, file, and folder chat — the "new" data structure)
// =====================================================================

/** Raw history item from stream-format endpoints (file/folder/channel) */
export interface StreamHistoryItem {
    id: number;
    is_bot: boolean;
    message: string; // JSON string: {"content": "...", "reasoning_content": "..."} or {"query": "...", "tags": [...]}
    category: string; // "question" | "answer"
    type: string;
    flow_id: string;
    chat_id: string;
    user_id: number;
    user_name: string;
    flow_name: string;
    create_time: string;
    update_time: string;
    sender: string;
    [key: string]: any;
}

/** Parse a stream-format history item → ChatMessage */
export function parseStreamHistoryItem(raw: StreamHistoryItem): ChatMessage {
    let displayText = "";
    try {
        const parsed = JSON.parse(raw.message);
        if (raw.is_bot) {
            // Bot messages: { content, reasoning_content }
            const reasoning = parsed.reasoning_content || "";
            const content = parsed.content || "";
            displayText = reasoning
                ? `:::thinking\n${reasoning}\n:::\n${content}`
                : content;
        } else {
            // User messages: { query, tags? }
            displayText = parsed.query || parsed.text || raw.message;
            // Re-encode the first tag (if any) into the same `:::tag {...}:::`
            // prefix the live send path uses, so the user bubble can render
            // the chip after a history reload.
            const firstTag = Array.isArray(parsed.tags) ? parsed.tags[0] : null;
            if (firstTag && typeof firstTag.name === "string") {
                const tagJson = JSON.stringify({
                    id: Number(firstTag.id) || 0,
                    name: firstTag.name,
                });
                displayText = `:::tag ${tagJson}:::\n${displayText}`;
            }
        }
    } catch {
        displayText = raw.message || "";
    }

    return {
        messageId: String(raw.id),
        parentMessageId: "",
        conversationId: raw.chat_id || "",
        sender: raw.is_bot ? "AI" : "User",
        user_id: raw.user_id,
        user_name: raw.user_name,
        text: displayText,
        isCreatedByUser: !raw.is_bot,
        createdAt: raw.create_time,
        error: false,
        flow_name: raw.flow_name,
        liked: raw.liked,
        citations: Array.isArray(raw.citations) ? raw.citations : null,
    };
}

// =====================================================================
// Knowledge Space — Single File Chat
// =====================================================================

/** Get the full SSE URL for single-file chat */
export function getFileChatSSEUrl(
    spaceId: string | number,
    fileId: string | number
): string {
    const base = (nativeWorkspacePath ?? import.meta.env.BASE_URL)?.replace(/\/$/, "") || "";
    return `${base}/api/v1/knowledge/space/${spaceId}/chat/file/${fileId}`;
}

/** Fetch single-file chat history (POST endpoint) */
export async function getFileChatHistory(
    spaceId: string | number,
    fileId: string | number
): Promise<ChatMessage[]> {
    if (!spaceId || !fileId) return [];
    const res = await http.get(
        `/api/v1/knowledge/space/${spaceId}/chat/file/${fileId}/history`
    );
    const items: StreamHistoryItem[] = Array.isArray(res?.data) ? res.data : [];
    // Backend returns newest-first; reverse for chronological order
    return hydrateStreamChatCitations(items.reverse().map(parseStreamHistoryItem), resolveCitationDetails);
}

/** Delete single-file chat history */
export async function clearFileChatHistory(
    spaceId: string | number,
    fileId: string | number
): Promise<void> {
    await http.delete(
        `/api/v1/knowledge/space/${spaceId}/chat/file/${fileId}/history`
    );
}

// =====================================================================
// Knowledge Space — Folder / Space Chat
// =====================================================================

/** Folder session record returned by the sessions API */
export interface FolderSession {
    chat_id: string;
    flow_id: string;
    flow_name: string;
    /** User-visible title; may be empty until renamed or title generation */
    name?: string | null;
    create_time: string;
    update_time: string;
    [key: string]: any;
}

/** Get the SSE URL for folder/space chat */
export function getFolderChatSSEUrl(spaceId: string | number): string {
    const base = (nativeWorkspacePath ?? import.meta.env.BASE_URL)?.replace(/\/$/, "") || "";
    return `${base}/api/v1/knowledge/space/${spaceId}/chat/folder`;
}

/** Fetch folder/space session list */
export async function getFolderSessions(
    spaceId: string | number,
    folderId?: string | number
): Promise<FolderSession[]> {
    const params: Record<string, unknown> = {};
    if (folderId != null && folderId !== "") params.folder_id = folderId;
    const res = await http.get(
        `/api/v1/knowledge/space/${spaceId}/chat/folder/session`,
        { params }
    );
    // The response interceptor returns (does not throw) on a status_code===500
    // envelope, so res.data can be a non-array error object. Coerce to an array
    // so consumers that render sessions.map() never crash.
    return Array.isArray(res?.data) ? res.data : [];
}

/** Create a new folder/space chat session, returns session data (contains chat_id) */
export async function createFolderSession(
    spaceId: string | number,
    folderId?: number
): Promise<FolderSession> {
    const body: Record<string, unknown> = {};
    if (folderId != null) body.folder_id = folderId;
    const res = await http.post(
        `/api/v1/knowledge/space/${spaceId}/chat/folder/session`,
        body
    );
    return res?.data;
}

/** Delete a folder/space chat session */
export async function deleteFolderSession(
    spaceId: string | number,
    chatId: string,
    folderId?: number
): Promise<void> {
    const body: Record<string, unknown> = { chat_id: chatId };
    if (folderId != null) body.folder_id = folderId;
    await http.deleteWithOptions(
        `/api/v1/knowledge/space/${spaceId}/chat/folder/session`,
        { data: body }
    );
}

/** Rename a chat session (POST /api/v1/chat/conversation/rename) */
export async function renameConversation(
    chatId: string,
    name: string
): Promise<void> {
    await http.post(`/api/v1/chat/conversation/rename`, {
        conversationId: chatId,
        name: name.trim(),
    });
}

/** Fetch folder/space chat history for a specific session */
export async function getFolderChatHistory(
    spaceId: string | number,
    params: {
        folderId?: string | number;
        chatId?: string;
        pageSize?: number;
    }
): Promise<ChatMessage[]> {
    const queryParams: Record<string, unknown> = {};
    if (params.folderId != null && params.folderId !== "")
        queryParams.folder_id = params.folderId;
    if (params.chatId) queryParams.chat_id = params.chatId;
    if (params.pageSize) queryParams.page_size = params.pageSize;

    const res = await http.get(
        `/api/v1/knowledge/space/${spaceId}/chat/folder/history`,
        { params: queryParams }
    );
    const items: StreamHistoryItem[] = Array.isArray(res?.data) ? res.data : [];
    // Backend returns newest-first; reverse for chronological order
    return hydrateStreamChatCitations(items.reverse().map(parseStreamHistoryItem), resolveCitationDetails);
}

/**
 * Fresh link for one attachment of one conversation.
 *
 * The link stored on the message was signed at upload time and expires; the
 * backend re-signs from the object it recorded for that conversation. Returns
 * null when the file is no longer retrievable (cleared storage, or an upload
 * from before attachments were kept), which the caller renders as such.
 */
export async function getAttachmentUrl(
    conversationId: string,
    fileId: string,
): Promise<string | null> {
    try {
        // The wrapper unwraps `data` for some callers and not others, so accept both.
        const res = await http.get<{ url?: string } | { data?: { url?: string } }>(
            API.attachmentUrl(conversationId, fileId),
        );
        const payload = (res as { data?: { url?: string } })?.data ?? (res as { url?: string });
        return payload?.url ?? null;
    } catch {
        return null;
    }
}
