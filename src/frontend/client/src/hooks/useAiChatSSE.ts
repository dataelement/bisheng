// @ts-strict-ignore
/**
 * SSE hook for v2.5 Agent-mode chat streaming.
 *
 * Backend event shape (ChatResponse): { category, type, message, chat_id, message_id? }.
 * Supported categories / types:
 *   agent_thinking / stream   → append delta to the open thinking event
 *   agent_thinking / end      → finalise duration_ms on the open thinking event
 *   agent_tool_call / start   → push a new inflight tool_call event
 *   agent_tool_call / end     → update the matching tool_call event with results/error
 *   agent_answer / stream     → append delta to responseText
 *   agent_answer / end        → stamp final responseText
 *
 * The hook maintains a single ordered `events` array (AgentEvent[]) that the
 * frontend renders directly — no segment_idx / after_segment cross-refs.
 *
 * Legacy / older payload shapes (`event: on_*_delta` and plain `text`) are
 * still accepted so old chat flows keep working.
 */
import { createBrowserNetworkFailure, dailyFailureMetadata, localizedBusinessFailure, parseFailureInfo, type DailyFailureMetadata, type FailureInfo } from "~/utils/failureInfo";
import { SSE } from "sse.js";
import type { AgentEvent, ChatMessage, ContentPart } from "~/api/chatApi";
import { getSSEUrl } from "~/api/chatApi";

/**
 * Structured update emitted as agent SSE events stream in. Consumers merge
 * these fields into the current assistant message.
 */
export interface AgentPatch {
    messageId?: string;
    createdAt?: string;
    /** Running text of the final answer (accumulates across stream deltas). */
    text?: string;
    /** Full ordered event log — thinking + tool_call entries in arrival order. */
    events?: AgentEvent[];
    /** Category hint — set to 'agent_answer' once the agent stream lands. */
    category?: string;
    /** True once the final `agent_answer.end` event has been received. */
    finalised?: boolean;
}

export interface SSESubmission {
    payload: Record<string, any>;
    userMessage: ChatMessage;
    /** Optional SSE endpoint URL override. Defaults to workstation SSE URL. */
    sseUrl?: string;
    onCreated: (conversationId: string, userMsg: ChatMessage) => void;
    /** Legacy callback — emits an envelope string for old `:::thinking:::` UI. */
    onMessage: (text: string, messageId: string) => void;
    /**
     * v2.5 native update — fires on every relevant agent_* SSE event with the
     * latest structured snapshot. Supersedes `onMessage` for new flows.
     * `onMessage` is still invoked for backward compat (tests / legacy bubble).
     */
    onAgentUpdate?: (patch: AgentPatch) => void;
    onFinal: (data: any) => void;
    /** `errorCode` is the backend status_code from the SSE error envelope (e.g.
        12046 = LLM rate limit), used downstream to pick calm-retry vs red-error UI.
        `meta` carries the envelope's classified `error_type` and the raw upstream
        text, which the error card renders as its copy + "view details" body. */
    onError: (
        error: string,
        errorCode?: number,
        meta?: DailyFailureMetadata,
    ) => void;
    onStart: () => void;
    onEnd: () => void;
    /**
     * F035 Track J (TJ-6): task-mode handoff. When this turn was submitted with
     * `task_mode:true`, the unified entry replies with a single
     * `linsight_task_handoff` SSE event carrying the linsight session_version id
     * + the (possibly newly created) chat_id, then closes the stream. The caller
     * then drives start-execute + the task WS — the turn stays in this same
     * daily conversation, no /linsight navigation.
     */
    onTaskHandoff?: (data: { session_version_id: string; chat_id: string }) => void;
    /** Daily chat: server finished parse-time cover extraction for attachments. */
    onQuestionFilesUpdate?: (data: { messageId?: string; files: any[] }) => void;
}

/** Handle over one live SSE chat stream. */
export interface ChatStreamHandle {
    /** Tear the stream down. Safe to call after it already finished. */
    close: () => void;
}

/**
 * Open one SSE chat stream.
 *
 * Deliberately NOT a hook. The backend runs the whole agent turn *inside* this
 * response generator, so tearing the connection down mid-turn kills the
 * generation server-side (it persists whatever it had, flagged as an error).
 * When the stream lived in a component effect, switching to another
 * conversation unmounted it and did exactly that. Callers now own the handle
 * and decide when a turn ends.
 */
export function openChatStream(
    submission: SSESubmission,
    localize: (key: string, options?: any) => string,
): ChatStreamHandle {
    const {
        payload,
        userMessage,
        onCreated,
        onMessage,
        onAgentUpdate,
        onFinal,
        onError,
        onStart,
        onEnd,
        onTaskHandoff,
        onQuestionFilesUpdate,
    } = submission;


    // ---- Agent-mode accumulators ---------------------------------------
    const events: AgentEvent[] = [];
    let currentThinkingIdx: number | null = null;
    const toolCallIdx = new Map<string, number>();
    let responseText = "";
    let currentMessageId = "";

    /** Concatenate every thinking event's content (for the legacy envelope). */
    const thinkingText = () =>
        events
            .filter((e): e is Extract<AgentEvent, { type: "thinking" }> =>
                e.type === "thinking",
            )
            .map((e) => e.content)
            .join("\n\n");

    const legacyEnvelope = () => {
        const tt = thinkingText();
        return tt ? `:::thinking\n${tt}\n:::\n${responseText}` : responseText;
    };
    const emitLegacy = () =>
        onMessage(legacyEnvelope(), currentMessageId);
    const emitAgent = (patch: AgentPatch) => {
        if (!onAgentUpdate) return;
        onAgentUpdate({
            messageId: currentMessageId || undefined,
            ...patch,
        });
    };
    const snapshot = (): AgentEvent[] => events.map((e) => ({ ...e }));

    const sseUrl = submission.sseUrl || getSSEUrl();
    const sse = new SSE(sseUrl, {
        payload: JSON.stringify(payload),
        headers: { "Content-Type": "application/json" },
    });

    // Watchdog: if SSE closes (server done / network drop) without firing
    // our explicit `final`/`error`/`cancel` paths, the send button would
    // stay stuck in "stop" state. Guarantee a single onEnd().
    let endCalled = false;
    let expectedClose = false;
    let closedByCaller = false;
    let failureReported = false;
    let networkFailure: FailureInfo | undefined;
    const handleOffline = () => {
        if (endCalled || expectedClose) return;
        reportNetworkFailure();
        sse.close();
        safeEnd();
    };
    const reportNetworkFailure = () => {
        if (endCalled || expectedClose) return;
        expectedClose = true;
        failureReported = true;
        networkFailure ??= createBrowserNetworkFailure();
        onError(localize("api_errors.failure_network"), undefined, { failureInfo: networkFailure });
    };
    const safeEnd = () => {
        if (endCalled) return;
        endCalled = true;
        if (typeof window !== 'undefined') window.removeEventListener('offline', handleOffline);
        onEnd();
    };

    sse.addEventListener("open", () => {
        if (!endCalled && !closedByCaller) onStart();
    });

    sse.addEventListener("readystatechange", (e: any) => {
        // sse.js exposes readyState: 0=connecting, 1=open, 2=closed.
        if (e?.readyState === 2) {
            reportNetworkFailure();
            safeEnd();
        }
    });

    sse.addEventListener("message", (e: MessageEvent) => {
        // A stopped turn must not update the active answer if another turn has started.
        if (endCalled || closedByCaller) return;
        try {
            const data = JSON.parse(e.data);
            console.log("[SSE] raw event:", data);

            // --- F035 Track J (TJ-6): task-mode handoff ---
            // Unified entry replies with a single handoff event then closes;
            // hand the SV/chat ids to the caller and let the readystatechange
            // watchdog fire onEnd when the stream drops.
            if (data.event === "linsight_task_handoff") {
                expectedClose = true;
                const handoff = data.data || {};
                onTaskHandoff?.({
                    session_version_id: String(handoff.session_version_id ?? ""),
                    chat_id: String(handoff.chat_id ?? ""),
                });
                return;
            }

            // --- final: stream complete ---
            if (data.final != null) {
                expectedClose = true;
                onFinal(data);
                safeEnd();
                return;
            }

            // --- created: conversation init ---
            if (data.created != null) {
                const mergedUser = { ...userMessage, ...data.message };
                onCreated(
                    data.message?.conversationId || userMessage.conversationId,
                    mergedUser,
                );
                return;
            }

            // --- v2.5 Agent-mode SSE ---
            if (data.category != null) {
                const { category, type, message, message_id } = data;

                if (category === "agent_thinking" && type === "stream") {
                    const delta: string = message?.content ?? "";
                    if (!delta) return;
                    if (currentThinkingIdx == null) {
                        events.push({
                            type: "thinking",
                            content: "",
                            started_at: Date.now(),
                        });
                        currentThinkingIdx = events.length - 1;
                    }
                    const ev = events[currentThinkingIdx] as Extract<
                        AgentEvent,
                        { type: "thinking" }
                    >;
                    ev.content += delta;
                    emitLegacy();
                    emitAgent({ events: snapshot() });
                    return;
                }

                if (category === "agent_thinking" && type === "end") {
                    const durationMs = Number(message?.duration_ms) || 0;
                    if (currentThinkingIdx != null) {
                        const ev = events[currentThinkingIdx] as Extract<
                            AgentEvent,
                            { type: "thinking" }
                        >;
                        ev.duration_ms = durationMs;
                        ev.ended_at = Date.now();
                        currentThinkingIdx = null;
                    }
                    emitAgent({ events: snapshot() });
                    return;
                }

                if (category === "agent_tool_call") {
                    const tcId: string =
                        message?.tool_call_id || `tc_${events.length}`;

                    if (type === "start") {
                        // Starting a tool implicitly closes any in-flight
                        // thinking event (backend emits an explicit /end
                        // too, but belt-and-braces).
                        currentThinkingIdx = null;
                        const entry: AgentEvent = {
                            type: "tool_call",
                            tool_call_id: tcId,
                            tool_name: message?.tool_name || "",
                            display_name: message?.display_name,
                            tool_type: message?.tool_type,
                            args: message?.args,
                            failure_info: parseFailureInfo(message?.failure_info),
                            inflight: true,
                            started_at: Date.now(),
                        };
                        events.push(entry);
                        toolCallIdx.set(tcId, events.length - 1);
                        responseText += `\n\n> ⏳ ${localize("com_tools.tool_running_detail", { 0: entry.display_name || entry.tool_name })}\n\n`;
                    } else if (type === "end") {
                        const idx = toolCallIdx.get(tcId);
                        if (idx != null) {
                            const prev = events[idx] as Extract<
                                AgentEvent,
                                { type: "tool_call" }
                            >;
                            const endedAt = Date.now();
                            events[idx] = {
                                ...prev,
                                display_name:
                                    message?.display_name || prev.display_name,
                                tool_type: message?.tool_type || prev.tool_type,
                                args: message?.args ?? prev.args,
                                results: message?.results,
                                error: message?.error ?? null,
                                failure_info: parseFailureInfo(message?.failure_info) ?? prev.failure_info,
                                inflight: false,
                                ended_at: endedAt,
                                duration_ms:
                                    prev.started_at != null
                                        ? endedAt - prev.started_at
                                        : prev.duration_ms,
                            };
                        }
                        const tn =
                            message?.display_name || message?.tool_name || "tool";
                        responseText += message?.error
                            ? `> ⚠️ ${localize("com_tools.tool_failure_detail", { 0: tn, 1: message.error })}\n\n`
                            : `> ✅ ${localize("com_tools.tool_done_detail", { 0: tn })}\n\n`;
                    }
                    emitLegacy();
                    emitAgent({ events: snapshot() });
                    return;
                }

                if (category === "agent_answer") {
                    if (type === "stream") {
                        const delta = message?.msg;
                        if (delta) {
                            responseText += delta;
                            const last = events[events.length - 1];
                            if (last && last.type === "text") {
                                last.content += delta;
                            } else {
                                events.push({ type: "text", content: delta });
                            }
                        }
                    } else if (type === "end") {
                        expectedClose = true;
                        if (message_id) currentMessageId = String(message_id);
                        // `message.msg` on the end event is the final full
                        // string; prefer it to accumulated deltas.
                        if (typeof message?.msg === "string") {
                            responseText = message.msg;
                        }
                        // Backend may send a fresh `events` snapshot on
                        // end — trust it if present so truncation or
                        // retries can't desync.
                        if (Array.isArray(message?.events)) {
                            events.length = 0;
                            for (const ev of message.events) events.push(ev);
                        }
                        emitAgent({
                            text: responseText,
                            events: snapshot(),
                            category: "agent_answer",
                            finalised: true,
                            createdAt: typeof data.create_time === "string" ? data.create_time : undefined,
                        });
                        emitLegacy();
                        return;
                    }
                    emitLegacy();
                    emitAgent({ text: responseText, events: snapshot() });
                    return;
                }

                if (category === "processing") {
                    return;
                }

                if (category === "question" && type === "update" && Array.isArray(message?.files)) {
                    onQuestionFilesUpdate?.({
                        messageId: message_id != null ? String(message_id) : undefined,
                        files: message.files,
                    });
                    return;
                }

                if (category === "question") {
                    // Initial question/over events carry no post-parse metadata.
                    return;
                }

                console.log("[SSE] unknown category:", category);
                return;
            }

            // --- legacy event-based delta streaming (pre-v2.5 flows) ---
            if (data.event != null) {
                const eventType = data.event;

                if (eventType === "on_run_step") {
                    const msgId =
                        data.data?.stepDetails?.message_creation?.message_id || "";
                    if (msgId) currentMessageId = msgId;
                    return;
                }

                if (eventType === "on_reasoning_delta") {
                    const deltaContent = data.data?.delta?.content;
                    if (Array.isArray(deltaContent)) {
                        for (const part of deltaContent as ContentPart[]) {
                            if (part.type === "think" && part.think) {
                                if (currentThinkingIdx == null) {
                                    events.push({ type: "thinking", content: "" });
                                    currentThinkingIdx = events.length - 1;
                                }
                                const ev = events[currentThinkingIdx] as Extract<
                                    AgentEvent,
                                    { type: "thinking" }
                                >;
                                ev.content += part.think;
                            }
                        }
                    }
                    onMessage(
                        `:::thinking\n${thinkingText()}\n:::`,
                        currentMessageId,
                    );
                    return;
                }

                if (eventType === "on_message_delta") {
                    const deltaContent = data.data?.delta?.content;
                    if (Array.isArray(deltaContent)) {
                        for (const part of deltaContent as ContentPart[]) {
                            if (part.type === "text" && part.text) {
                                responseText += part.text;
                            }
                        }
                    }
                    onMessage(legacyEnvelope(), currentMessageId);
                    return;
                }

                console.log("[SSE] unknown event:", eventType);
                return;
            }

            // --- fallback: simple text streaming (legacy format) ---
            if (data.text != null || data.response != null || data.message != null) {
                const text = data.text ?? data.response ?? "";
                const messageId = data.messageId ?? "";
                if (text) onMessage(text, messageId);
            }
        } catch (err) {
            console.error("[SSE] Failed to parse message:", err);
        }
    });

    sse.addEventListener("error", (e: MessageEvent) => {
        if (endCalled || closedByCaller || failureReported) return;
        try {
            const data = JSON.parse(e.data);
            // Resolve the SSE error envelope ({ status_code, status_message,
            // data }) through the shared api_errors.<code> i18n logic, falling
            // back to legacy plain-text shapes, then a generic message.
            const resolved = localizedBusinessFailure(data?.status_code, localize, data?.data);
            const code = typeof data?.status_code === "number" ? data.status_code : undefined;
            // `data.data` carries the backend's classification alongside the
            // localized copy: without it the bubble could only ever say
            // "服务器错误" and the upstream reason (which file, which service,
            // what it actually said) was dropped on the floor.
            const payload = data?.data ?? {};
            expectedClose = true;
            failureReported = true;
            onError(resolved || localize("workstation.chat.answer_failed"), code, dailyFailureMetadata(payload));
        } catch {
            // Non-JSON payload — the stream dropped rather than the backend
            // reporting a typed failure (gateway/proxy timeout, worker restart).
            const status = (e as MessageEvent & { responseCode?: number }).responseCode;
            if (status === 0 || (typeof navigator !== 'undefined' && navigator.onLine === false)) {
                reportNetworkFailure();
            } else {
                expectedClose = true;
                failureReported = true;
                onError(localize("workstation.chat.answer_failed"), status);
            }
        }
        safeEnd();
    });

    sse.addEventListener("cancel", () => {
        expectedClose = true;
        safeEnd();
    });

    // An open XHR can remain pending after connectivity disappears, without an
    // error/close callback. The browser's offline signal must end that turn too.
    if (typeof window !== 'undefined') window.addEventListener('offline', handleOffline);
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        handleOffline();
    } else {
        sse.stream();
    }

    return {
        close: () => {
            // readyState <= 1 means connecting/open — we are aborting a LIVE
            // turn rather than tidying up a finished one. Dispatching `cancel`
            // routes it through the same single-shot watchdog as a natural end,
            // so the caller's streaming flag can never get stuck on.
            const isCancelled = sse.readyState <= 1;
            closedByCaller = true;
            expectedClose = true;
            sse.close();
            if (isCancelled) sse.dispatchEvent(new Event("cancel"));
        },
    };
}
