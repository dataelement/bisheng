/**
 * Messages the user sends into a run (daily mode or deep research) while it works.
 *
 * When the run reads such a message, the backend records it on the answer's
 * timeline as a `user_message` call (`inbox_middleware.user_message_events` for
 * daily mode, a task step for deep research). The timeline then shows the
 * message at that point and the run's later output below it. The message's own
 * row in the list would show it a second time, so the list drops the rows whose
 * message is on a timeline, and moves the rows still waiting to be read out of
 * the list (they wait above the input box).
 * No React, no HTTP.
 */
import type { ChatMessage } from '~/api/chatApi';
import { queueIdOf } from '~/hooks/unifiedRun';

export const USER_MESSAGE_STEP_TYPE = 'user_message';
/** Call id of the step: this prefix + the message's inbox id. */
const STEER_CALL_ID_PREFIX = 'steer-';

/** Inbox id of the message a `user_message` step records, or null for any other call id. */
export function steerIdOfCallId(callId: string | null | undefined): string | null {
    return callId?.startsWith(STEER_CALL_ID_PREFIX) ? callId.slice(STEER_CALL_ID_PREFIX.length) : null;
}

/** The fields of a stored step this module reads. */
interface StepLike {
    call_id?: string;
    step_type?: string;
}

export interface SteerRowSplit {
    /** Rows to show in the message list. Same array as the input when nothing moved. */
    messages: ChatMessage[];
    /** Messages sent into the run in progress and not read yet. */
    pending: ChatMessage[];
}

/**
 * Split the message list for display.
 *
 * - A user row whose message is on an answer's timeline leaves the list. The
 *   timeline is the answer's `events` (run in progress, or a stored daily
 *   answer), or for a stored deep-research turn its steps (`stepsOf(versionId)`).
 * - A user row still queued behind the run in progress moves to `pending`. It
 *   enters the timeline when the run reads it.
 *
 * Every other row stays: a message read by a relay run is the question of the
 * next turn and is on no timeline.
 */
export function splitSteerRows(
    messages: ChatMessage[],
    stepsOf: (versionId: string) => StepLike[] | null | undefined,
    queued: Record<string, unknown> | null | undefined,
): SteerRowSplit {
    const onTimeline = new Set<string>();
    for (const row of messages) {
        if (row.isCreatedByUser) continue;
        for (const event of row.events ?? []) {
            const id =
                event.type === 'tool_call' && event.tool_type === USER_MESSAGE_STEP_TYPE
                    ? steerIdOfCallId(event.tool_call_id)
                    : null;
            if (id) onTimeline.add(id);
        }
        for (const step of (row.linsightSessionVersionId && stepsOf(row.linsightSessionVersionId)) || []) {
            const id = step?.step_type === USER_MESSAGE_STEP_TYPE ? steerIdOfCallId(step.call_id) : null;
            if (id) onTimeline.add(id);
        }
    }

    const waiting = queued ?? {};
    const kept: ChatMessage[] = [];
    const pending: ChatMessage[] = [];
    // The answer row the current block of user rows follows.
    let answer: ChatMessage | null = null;
    for (const row of messages) {
        if (!row.isCreatedByUser) {
            answer = row;
            kept.push(row);
            continue;
        }
        const id = queueIdOf(row);
        if (onTimeline.has(id)) continue;
        if (answer?.liveRunId && (waiting[id] || row.steerQueued)) {
            pending.push(row);
            continue;
        }
        kept.push(row);
    }
    return { messages: kept.length === messages.length ? messages : kept, pending };
}
