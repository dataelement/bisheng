/**
 * F035 Track J (TJ-7): inline task-turn panel.
 *
 * Renders ONE task turn's execution detail embedded in the daily message
 * stream (not the full-page /linsight view). A task turn is a bot ChatMessage
 * with `category==='task'` + `linsightSessionVersionId`; this panel reuses the
 * leaf execution components (ExecutionTimeline / TaskStepRow / ClarifyCard /
 * ResultSection / TaskPanel) keyed by that SV.
 *
 * Two hydration paths:
 *  - LIVE (just submitted this session): `linsightMapState[svid]` is already
 *    seeded by useAiChat's handoff handler; the WS pump (self-guards on
 *    status===Running) drives it. We just render from the store.
 *  - HISTORY (page refresh / loaded from message history): the store is empty,
 *    so we lazy-load the execution detail by SV (session-version-list + task
 *    list) and seed the store. An in-flight turn (status in_progress) then
 *    reconnects the WS automatically; a completed one stays read-only.
 *
 * The question bubble and follow-up input are intentionally NOT rendered here —
 * the daily message list owns the linear Q→A flow, and a follow-up is just the
 * next daily turn (new SV under decision A). HITL clarify stays on the linsight
 * WS (sendInput).
 */
import { OctagonX } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { getLinsightSessionVersionList, getLinsightTaskList } from '~/api/linsight';
import { ResultSection } from '~/components/Linsight/Artifacts/ResultSection';
import type { ArtifactFile } from '~/components/Linsight/Artifacts/artifactUtils';
import { useLocalize } from '~/hooks';
import { useAutoScroll } from '~/hooks/useAutoScroll';
import { useLinsightManager } from '~/hooks/useLinsightManager';
import { useLinsightWebSocket } from '~/hooks/Websocket';
import { useLinsightQueuePolling } from '~/hooks/useLinsightQueuePolling';
import { SopStatus } from '~/store/linsight';
import { selectIsRunning, useRunStore } from '~/store/runStore';
import { useTaskTurnRetry } from '~/components/Chat/runPageContext';
import { collectDataCalls } from './dataCalls';
import { AnswerFallback } from './AnswerFallback';
import { BreathingRow } from './BreathingRow';
import { ClarifyCard } from './ClarifyCard';
import { QueueCard } from './QueueCard';
import { ExecutionLiveContext } from './executionLive';
import { useReportTaskTurnLoadFailed } from './taskTurnLoad';
import { ExecutionTimeline } from './ExecutionTimeline';
import { ResultPanel } from './ResultPanel';
import { ChatErrorCard, isTransientErrorType } from '~/components/ChatErrorCard';
import { TaskStepRow, type ExecTask } from './TaskStepRow';
import type { ExecStepEventData } from './stepUtils';
import { findPendingUserInput, hasRenderableTimeline, isTaskRunning, isTaskStarted, splitSessionPseudoTask } from './stepUtils';

interface TaskTurnPanelProps {
    /** linsight session_version id holding this turn's execution detail */
    versionId: string;
    /** persisted like/dislike verdict fallback (store value wins once hydrated) */
    liked?: number;
    /** show like/dislike (off for the read-only share view) */
    allowFeedback?: boolean;
    /** chat id of the hosting conversation (for the history lazy-load) */
    conversationId?: string;
    /** final answer text (fallback shown before the panel hydrates) */
    answer?: string;
    /** read-only (share page) — disable clarify input */
    readOnly?: boolean;
    /** Preview a result document in the chat-embedded inline workspace panel
        (ChatView owns it). A doc link opens the file directly — no drawer. */
    onPreviewFile?: (file: ArtifactFile) => void;
    /**
     * F004 (T061): false on the conversation page, which follows the run
     * events of its conversation. The panel then only shows what is stored: it opens no task
     * WebSocket and offers no clarify / cancel action (a question is answered
     * and a run is stopped through the page's send and stop entries). "Retry"
     * of a failed turn sends the turn's question again through the page's
     * send entry (`TaskTurnRetryContext`) instead of the task channel.
     * While the stored status still says "running" and the conversation has no
     * run in progress, it asks the server for the final state. Default true:
     * the carriers that follow no run events keep the task channel, except a
     * share page, which shows the stored snapshot only.
     */
    liveChannel?: boolean;
}

/** Waits between two "has this turn ended?" requests of a panel without a live channel. */
const REVIEW_RECONCILE_DELAYS_MS = [0, 2000, 5000, 10000];

export function TaskTurnPanel({ versionId, liked, allowFeedback = true, conversationId, answer, readOnly = false, onPreviewFile, liveChannel = true }: TaskTurnPanelProps) {
    const localize = useLocalize();
    // Share routes supply the token for history hydration and cannot continue
    // tasks, even when their carrier omits the explicit readOnly prop.
    const { token: shareToken } = useParams<{ token?: string }>();
    const retryReadOnly = readOnly || Boolean(shareToken);
    // A share page shows the stored snapshot only: no task WebSocket, no queue
    // polling, no clarify or cancel action (F004, decision 11).
    const channelOpen = liveChannel && !shareToken;
    const { getLinsight, retryConversation, switchAndUpdateLinsight, updateLinsight, reconcileLinsightFromServer } = useLinsightManager();
    // WS pump — self-guards on status===Running, so mounting it for a completed
    // historical turn is a no-op (no connection opened). Without a live channel
    // it gets no version id, so it never connects.
    const { sendInput, stop, networkFailure } = useLinsightWebSocket(channelOpen ? versionId : '');

    const linsight = getLinsight(versionId);
    const [loadFailed, setLoadFailedState] = useState(false);
    const [retrying, setRetrying] = useState(false);
    const retryPendingRef = useRef(false);
    // F004: retry entry of the conversation page; null everywhere else.
    const unifiedRetry = useTaskTurnRetry();
    const handleRetry = async () => {
        if (retryReadOnly || !linsight?.question || retryPendingRef.current) return;
        if (!liveChannel && !unifiedRetry) return;
        retryPendingRef.current = true;
        setRetrying(true);
        try {
            if (liveChannel) await retryConversation(versionId, linsight.question);
            else await unifiedRetry?.(linsight.question);
        } finally {
            retryPendingRef.current = false;
            setRetrying(false);
        }
    };
    // Also tell the hosting ChatView, whose workspace panel would otherwise show
    // a failed load as an empty deliverable list.
    const reportLoadFailed = useReportTaskTurnLoadFailed();
    const setLoadFailed = useCallback(
        (failed: boolean) => {
            setLoadFailedState(failed);
            reportLoadFailed(versionId, failed);
        },
        [versionId, reportLoadFailed],
    );
    // HISTORY hydration: no store entry yet → lazy-load this SV's detail.
    const loadedRef = useRef(false);
    useEffect(() => {
        if (!versionId || linsight || loadedRef.current) return;
        if (!conversationId || conversationId === 'new') return;
        loadedRef.current = true;
        // A remount retries the load; drop a stale failure marker first.
        setLoadFailed(false);
        (async () => {
            try {
                const versions = await getLinsightSessionVersionList(conversationId, shareToken || '');
                const item = (versions || []).find((v: any) => v.id === versionId);
                if (!item) {
                    setLoadFailed(true);
                    return;
                }
                const tasks = await getLinsightTaskList(versionId, item, shareToken || '');
                switchAndUpdateLinsight(versionId, { ...item, tasks });
            } catch (e) {
                console.error('[TaskTurnPanel] failed to load task detail:', e);
                setLoadFailed(true);
            }
        })();
    }, [versionId, conversationId, linsight, switchAndUpdateLinsight, setLoadFailed]);

    // On reload, session-level steps come back inside the "执行准备" pseudo-task;
    // lift them out so the rebuilt view matches the live one (inline + IntentRow).
    const { tasks, sessionSteps } = splitSessionPseudoTask<ExecTask>(
        (linsight?.tasks as any) || [],
        ((linsight as any)?.sessionSteps as ExecStepEventData[]) || [],
    );
    const status = linsight?.status;
    const running = status === SopStatus.Running;
    const completed = status === SopStatus.completed || status === SopStatus.FeedbackCompleted;
    const stopped = status === SopStatus.Stoped;
    const fileList: ArtifactFile[] = (linsight?.file_list as ArtifactFile[]) || [];

    const pendingInput = useMemo(
        () => (running ? findPendingUserInput(sessionSteps, tasks) : null),
        [running, sessionSteps, tasks],
    );

    // F004 (T061): no live channel. A stored status of "running" can be out of
    // date (the run ended after this panel loaded it). Once the conversation
    // has no run in progress, take the final state from the server.
    const conversationRunning = useRunStore(selectIsRunning(liveChannel ? '' : conversationId || ''));
    const notEnded = status === SopStatus.Running || status === SopStatus.NotStarted;
    useEffect(() => {
        if (liveChannel || !versionId || !notEnded || conversationRunning) return undefined;
        let cancelled = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const attempt = (index: number) => {
            if (cancelled || index >= REVIEW_RECONCILE_DELAYS_MS.length) return;
            timer = setTimeout(() => {
                if (cancelled) return;
                Promise.resolve(reconcileLinsightFromServer(versionId))
                    .then((adopted) => {
                        if (!adopted) attempt(index + 1);
                    })
                    .catch(() => attempt(index + 1));
            }, REVIEW_RECONCILE_DELAYS_MS[index]);
        };
        attempt(0);
        return () => {
            cancelled = true;
            if (timer) clearTimeout(timer);
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps -- reconcile fn identity is not a trigger
    }, [liveChannel, versionId, notEnded, conversationRunning]);

    // Queued in the worker queue: running but the worker hasn't started us yet
    // (no task list / steps produced). Poll queue-status only in this window so
    // the badge clears the moment the worker picks us up (index → 0) or any
    // execution output arrives over the WS.
    const noProgressYet = !tasks.length && !sessionSteps.length;
    // AC-36: the conversation page (no live channel) also asks while a stored turn
    // still waits in the worker queue, e.g. after a reload; a share page never asks.
    const followsQueue = channelOpen || (!liveChannel && !shareToken);
    useLinsightQueuePolling(versionId, followsQueue && running && noProgressYet);
    // Gate on noProgressYet too: once steps/tasks arrive polling stops and the
    // last-polled queueCount may stay stale >0, so this prevents the queue card
    // from lingering next to real task rows.
    const queueing = running && noProgressYet && (linsight?.queueCount || 0) > 0;

    // Does the session timeline already have content to render? Once deep-thinking
    // starts streaming, ExecutionTimeline owns the "working" signal (+ live-tail
    // through the gap), so the planning row must not run concurrently. Memo keyed
    // on the array reference: the WS pump replaces sessionSteps immutably per frame
    // (appendStepFrame folds same-call_id frames, so the length alone is no signal).
    const hasSessionTimeline = useMemo(() => hasRenderableTimeline(sessionSteps), [sessionSteps]);

    // Attachment ingest was moved off the submit request into the worker, which
    // claims the session (IN_PROGRESS ⇒ running) BEFORE parsing uploads/*. For a
    // large batch that is minutes with no task, no step and no queue position —
    // the panel had nothing to render and the run looked hung. Own that window
    // explicitly: nothing is being planned yet, so the planning row must not
    // claim it (the two are mutually exclusive by construction).
    const preparing = running && noProgressYet && !queueing;
    const planning = running && !queueing && !tasks.length && !pendingInput && !hasSessionTimeline && !preparing;

    const handleClarifySubmit = (taskId: string, ans: string) => {
        sendInput({ task_id: taskId || versionId, user_input: ans, files: [] });
    };

    // Auto-scroll (F6): this panel is embedded in the daily message stream and
    // owns no scroll container of its own (the message list does), and the daily
    // list only auto-scrolls on `messages` changes — NOT on this turn's internal
    // streaming (which mutates the Recoil store). So we follow new content here:
    // resolve the nearest scrollable ancestor of the panel root, then drive
    // useAutoScroll on it with the same streaming-tuned params as ExecutionFlow.
    const rootRef = useRef<HTMLDivElement>(null);
    const scrollRef = useRef<HTMLElement | null>(null);
    useEffect(() => {
        let el: HTMLElement | null = rootRef.current?.parentElement || null;
        while (el) {
            const overflowY = getComputedStyle(el).overflowY;
            if (overflowY === 'auto' || overflowY === 'scroll') break;
            el = el.parentElement;
        }
        scrollRef.current = el;
    }, []);
    useAutoScroll(scrollRef, [tasks, sessionSteps, status], {
        scrollBehavior: 'auto',
        threshold: 64,
        releaseOnScrollUp: true,
    });

    const dataCalls = useMemo(
        () => collectDataCalls(sessionSteps, ...tasks.map((task) => task.history)),
        [sessionSteps, tasks],
    );
    // Not hydrated yet — show the answer text fallback (or a thin loading hint).
    if (!linsight) {
        if (answer) return <AnswerFallback answer={answer} />;
        return loadFailed ? (
            <div className="text-[14px] leading-relaxed text-text-1">{localize('com_linsight_detail_load_failed')}</div>
        ) : (
            <div className="py-2 text-sm text-text-3">{localize('com_linsight_loading')}</div>
        );
    }

    return (
        // Liveness for the SESSION-LEVEL timeline (the planning thinking). This
        // context only reaches the session ExecutionTimeline below — TaskStepRow and
        // ConversationRound re-provide their own. So it answers exactly: "is the
        // planning phase still live?" Live ⇒ NOT a dangling step after the turn ends,
        // NOT a park (pendingInput: agent suspended on ask_user), AND no task has
        // started yet (!tasks.length). Once the first task appears the planning is
        // done, so the planning thinking must collapse to "已深度思考" instead of
        // lingering as a pulsing "正在深度思考" concurrent with the running task.
        <ExecutionLiveContext.Provider value={running && !pendingInput && !tasks.length}>
        <div ref={rootRef} className="w-full">
            {/* queueing card (auto-disappears when the worker picks us up) */}
            {queueing && followsQueue && <QueueCard position={linsight!.queueCount} onCancel={channelOpen ? stop : undefined} />}

            {/* session-level steps (planning-stage tools etc.); an answered clarify
                renders as an inline IntentRow at its chronological position here
                (时序内联) instead of being hoisted above the timeline. */}
            <ExecutionTimeline history={sessionSteps} />

            {/* pre-output breathing row: the worker holds us but has emitted
                nothing yet (deferred attachment ingest / run startup) */}
            {preparing && <BreathingRow state="preparing" />}

            {/* planning breathing row */}
            {planning && <BreathingRow state="planning" />}

            {/* task rows with nested sub-step flows — only show tasks execution has
                actually reached; not-started ones live in the pinned TaskPanel only. */}
            {tasks.filter((task) => isTaskStarted(task.status)).map((task) => (
                <TaskStepRow key={task.id} task={task} />
            ))}

            {/* active clarify card (HITL stays on linsight WS) */}
            {pendingInput && channelOpen && (
                <ClarifyCard data={pendingInput} disabled={readOnly} onSubmit={handleClarifySubmit} />
            )}

            {/* error / terminated banners */}
            {networkFailure && <ChatErrorCard failureInfo={networkFailure} />}
            {linsight.taskError && (
                <ChatErrorCard
                    errorCode={linsight?.taskErrorInfo?.error_code ?? linsight?.output_result?.error_code}
                    failureInfo={linsight?.taskErrorInfo?.failure_info ?? linsight?.output_result?.failure_info}
                    errorType={linsight.taskErrorInfo?.error_type}
                    detail={linsight.taskErrorInfo?.detail ?? linsight?.output_result?.detail}
                    referenceId={linsight.taskErrorInfo?.reference_id ?? linsight?.output_result?.reference_id}
                    fallbackMessage={linsight.taskError}
                    // Without a live channel the retry starts a new run, so it
                    // is offered only while the conversation has none in progress.
                    onRetry={(!liveChannel && (!unifiedRetry || conversationRunning)) || retryReadOnly || !linsight.question
                        || !isTransientErrorType(linsight.taskErrorInfo?.error_type)
                        ? undefined : handleRetry}
                    retrying={retrying}
                />
            )}
            {stopped && !linsight.taskError && (
                <div className="my-2 flex items-center gap-2 rounded-2xl border border-gray-200 bg-gray-50 px-4 py-3 text-sm text-gray-500">
                    <OctagonX size={16} className="shrink-0" />
                    {localize('com_linsight_task_terminated')}
                </div>
            )}


            {/* task checklist progress is rendered by <PinnedTaskPanel> pinned
                above the input (ChatView) — not inline in the message stream. */}

            {/* Persistent "still working" indicator — covers the quiet windows
                between tasks and, crucially, the final report-generation phase
                (status stays Running with no step events while the backend
                synthesizes get_final_result_file / the report), so the user does
                not mistake an in-progress task for a finished one. Gated on the
                TASK phase (tasks.length > 0) and no actively-running task — mirrors
                ExecutionFlow's `generating`. NOT `!planning`: once the planning row
                defers to the live deep-thinking node (时序内联), `!planning` would
                let this row surface concurrently with 正在深度思考 during the
                pre-task thinking phase. The deep-thinking node's live-tail owns the
                "working" signal until the first task arrives. */}
            {running && !queueing && !pendingInput && tasks.length > 0 && !tasks.some((t) => isTaskRunning(t.status)) && (
                <BreathingRow state="generating" />
            )}

            {/* artifacts: report link / answer markdown / file card. Clicking a
                document link opens it directly in ChatView's inline workspace
                panel (preview), replacing the legacy right-side drawer.
                messageId is this round's own task message row (one round = one
                svid = one row): feedback and the F132 memory notice key on it. */}
            {completed && (
                <ResultPanel
                    messageId={linsight?.message_id ?? undefined}
                    liked={linsight?.liked ?? liked}
                    allowFeedback={allowFeedback && !readOnly}
                    onLikedChange={(l) => updateLinsight(versionId, { liked: l })}
                >
                    <ResultSection
                        answer={linsight.output_result?.answer}
                        files={fileList}
                        versionId={versionId}
                        dataCalls={dataCalls}
                        citations={linsight.output_result?.citations}
                        citationAudit={linsight.output_result?.citation_audit}
                        messageId={linsight.message_id ?? undefined}
                        // The conversation workspace panel holds only the latest turn's id;
                        // stamp this turn's id so an earlier turn's file resolves against
                        // the version that owns it (backend owned_file_key).
                        onPreview={(file) => onPreviewFile?.({ ...file, versionId: file.versionId || versionId })}
                    />
                </ResultPanel>
            )}
        </div>
        </ExecutionLiveContext.Provider>
    );
}
