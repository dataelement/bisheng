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
import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { getLinsightSessionVersionList, getLinsightTaskList } from '~/api/linsight';
import { NotificationSeverity } from '~/common';
import { ChatErrorCard, isTransientErrorType } from '~/components/ChatErrorCard';
import { MessageTimestamp } from '~/components/Chat/MessageTimestamp';
import { ResultSection } from '~/components/Linsight/Artifacts/ResultSection';
import type { ArtifactFile } from '~/components/Linsight/Artifacts/artifactUtils';
import { getRecoveryModelCandidates } from '~/components/modelRateLimitRecoveryDialogHelpers';
import { useLocalize } from '~/hooks';
import { useGetBsConfig } from '~/hooks/queries/data-provider';
import { resolveDisplayedModelRateLimitState } from '~/hooks/queries/endpoints/modelRateLimitPolling';
import { useLinsightManager } from '~/hooks/useLinsightManager';
import { useLinsightWebSocket } from '~/hooks/Websocket';
import { useLinsightQueuePolling } from '~/hooks/useLinsightQueuePolling';
import usePrefersMobileLayout from '~/hooks/usePrefersMobileLayout';
import { useToastContext } from '~/Providers';
import { SopStatus } from '~/store/linsight';
import { AnswerFallback } from './AnswerFallback';
import { BreathingRow } from './BreathingRow';
import { getMobileTaskActivity } from './mobileTaskActivity';
import { ClarifyCard } from './ClarifyCard';
import { QueueCard } from './QueueCard';
import { ExecutionLiveContext } from './executionLive';
import { ExecutionTimeline } from './ExecutionTimeline';
import { ResultPanel } from './ResultPanel';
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
    /** Keep the shared task input model in sync after a switch is accepted. */
    onModelChange?: (modelId: string, modelName: string) => void;
    /** The hosting input's current model; omitted by standalone/history viewers. */
    retryModelId?: string | number;
}

export function TaskTurnPanel({ versionId, liked, allowFeedback = true, conversationId, answer, readOnly = false, onPreviewFile, onModelChange, retryModelId }: TaskTurnPanelProps) {
    const localize = useLocalize();
    const isMobile = usePrefersMobileLayout();
    const { showToast } = useToastContext();
    const { data: bsConfig } = useGetBsConfig();
    const { continueConversation, getLinsight, switchAndUpdateLinsight, updateLinsight } = useLinsightManager();
    // WS pump — self-guards on status===Running, so mounting it for a completed
    // historical turn is a no-op (no connection opened).
    const { sendInput, stop, networkFailure } = useLinsightWebSocket(versionId);

    const linsight = getLinsight(versionId);
    const [loadFailed, setLoadFailed] = useState(false);
    // On a share page (/workspace/share/:token) the lazy-load hits the same
    // workbench list/detail endpoints, which 403 a non-owner unless the share-token
    // header is sent. Pull it from the route so the backend's header_share_token_parser
    // authorizes the recipient (empty on normal chat routes → no header, as before).
    const { token: shareToken } = useParams<{ token?: string }>();
    const recoveryReadOnly = readOnly || Boolean(shareToken);

    // HISTORY hydration: no store entry yet → lazy-load this SV's detail.
    const loadedRef = useRef(false);
    useEffect(() => {
        if (!versionId || linsight || loadedRef.current) return;
        if (!conversationId || conversationId === 'new') return;
        loadedRef.current = true;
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
    }, [versionId, conversationId, linsight, switchAndUpdateLinsight]);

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
    const rateLimitInfo = linsight?.taskErrorInfo;
    const displayedRateLimitState = resolveDisplayedModelRateLimitState(
        bsConfig?.models,
        rateLimitInfo?.model_id,
        rateLimitInfo?.rate_limit_state,
    );
    const switchModelOptions = useMemo(
        () => getRecoveryModelCandidates(bsConfig?.models ?? [], rateLimitInfo?.model_id ?? ''),
        [bsConfig?.models, rateLimitInfo?.model_id],
    );
    const [retrying, setRetrying] = useState(false);
    const recoveryPendingRef = useRef(false);

    const handleRetry = async () => {
        if (recoveryReadOnly || !linsight?.question || recoveryPendingRef.current) return;
        recoveryPendingRef.current = true;
        setRetrying(true);
        try {
            if (retryModelId != null && retryModelId !== '') {
                await continueConversation(versionId, linsight.question, String(retryModelId));
            } else {
                await continueConversation(versionId, linsight.question);
            }
        } finally {
            recoveryPendingRef.current = false;
            setRetrying(false);
        }
    };

    const handleSwitchModel = async (targetModelId: string) => {
        if (recoveryReadOnly || !linsight?.question || recoveryPendingRef.current) return;
        recoveryPendingRef.current = true;
        setRetrying(true);
        try {
            const accepted = await continueConversation(versionId, linsight.question, targetModelId);
            if (accepted) {
                const selectedModel = bsConfig?.models.find(
                    (model) => String(model.id) === String(targetModelId),
                );
                onModelChange?.(
                    targetModelId,
                    selectedModel?.displayName || selectedModel?.name || '',
                );
            } else {
                showToast?.({
                    message: localize('com_message.switch_rejected'),
                    severity: NotificationSeverity.ERROR,
                });
            }
        } finally {
            recoveryPendingRef.current = false;
            setRetrying(false);
        }
    };

    const pendingInput = useMemo(
        () => (running ? findPendingUserInput(sessionSteps, tasks) : null),
        [running, sessionSteps, tasks],
    );

    // Queued in the worker queue: running but the worker hasn't started us yet
    // (no task list / steps produced). Poll queue-status only in this window so
    // the badge clears the moment the worker picks us up (index → 0) or any
    // execution output arrives over the WS.
    const noProgressYet = !tasks.length && !sessionSteps.length;
    useLinsightQueuePolling(versionId, running && noProgressYet);
    // Gate on noProgressYet too: once steps/tasks arrive polling stops and the
    // last-polled queueCount may stay stale >0, so this prevents the queue card
    // from lingering next to real task rows.
    const queueing = running && noProgressYet && (linsight?.queueCount || 0) > 0;

    // Folded deltas replace the array without changing its length.
    const hasSessionTimeline = useMemo(
        () => !isMobile && hasRenderableTimeline(sessionSteps),
        [isMobile, sessionSteps],
    );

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

    // The hosting message list owns follow-to-bottom for all task turns. A
    // controller per historical turn would compete over the same scroll box.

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
        <div className="w-full">
            {/* queueing card (auto-disappears when the worker picks us up) */}
            {queueing && <QueueCard position={linsight!.queueCount} onCancel={stop} />}

            {/* session-level steps (planning-stage tools etc.); an answered clarify
                renders as an inline IntentRow at its chronological position here
                (时序内联) instead of being hoisted above the timeline. */}
            <ExecutionTimeline history={sessionSteps} />

            {/* pre-output breathing row: the worker holds us but has emitted
                nothing yet (deferred attachment ingest / run startup) */}
            {preparing && <BreathingRow state="preparing" />}

            {/* planning breathing row */}
            {planning && !isMobile && <BreathingRow state="planning" />}
            {isMobile && running && !queueing && !pendingInput && !preparing && (
                <BreathingRow state={getMobileTaskActivity(sessionSteps, tasks)} />
            )}

            {/* task rows with nested sub-step flows — only show tasks execution has
                actually reached; not-started ones live in the pinned TaskPanel only. */}
            {tasks.filter((task) => isTaskStarted(task.status)).map((task) => (
                <TaskStepRow key={task.id} task={task} />
            ))}

            {/* active clarify card (HITL stays on linsight WS) */}
            {pendingInput && (
                <ClarifyCard data={pendingInput} disabled={readOnly} onSubmit={handleClarifySubmit} />
            )}

            {/* error / terminated banners */}
            {networkFailure && <ChatErrorCard failureInfo={networkFailure} />}
            {linsight.taskError && (
                <ChatErrorCard
                    errorCode={linsight?.taskErrorInfo?.error_code ?? linsight?.output_result?.error_code}
                    failureInfo={linsight?.taskErrorInfo?.failure_info ?? linsight?.output_result?.failure_info}
                    errorType={linsight.taskErrorInfo?.error_type}
                    detail={linsight.taskErrorInfo?.detail}
                    fallbackMessage={linsight.taskError}
                    onRetry={
                        recoveryReadOnly
                        || !isTransientErrorType(linsight.taskErrorInfo?.error_type)
                        || !linsight.question
                            ? undefined
                            : handleRetry
                    }
                    retrying={retrying}
                    rateLimitState={
                        rateLimitInfo?.error_type === 'rate_limit'
                            ? displayedRateLimitState
                            : undefined
                    }
                    onSwitchModel={
                        recoveryReadOnly || rateLimitInfo?.error_type !== 'rate_limit'
                            ? undefined
                            : handleSwitchModel
                    }
                    switchModelOptions={switchModelOptions}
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
            {!isMobile && running && !queueing && !pendingInput && tasks.length > 0 && !tasks.some((t) => isTaskRunning(t.status)) && (
                <BreathingRow state="generating" />
            )}

            {/* artifacts: report link / answer markdown / file card. Clicking a
                document link opens it directly in ChatView's inline workspace
                panel (preview), replacing the legacy right-side drawer. */}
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
                        onPreview={(file) => onPreviewFile?.(file)}
                    />
                </ResultPanel>
            )}
            {linsight.resultSavedAt && (completed || (stopped && linsight.taskError)) && (
                <MessageTimestamp savedAt={linsight.resultSavedAt} />
            )}
        </div>
        </ExecutionLiveContext.Provider>
    );
}
