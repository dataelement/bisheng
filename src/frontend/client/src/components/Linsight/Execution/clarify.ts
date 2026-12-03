/**
 * Clarify (user_input) parsing and answer composition. Split out of stepUtils.ts.
 */
import type { RunAskUserData } from '~/store/runEventTypes';
import type { ExecStepEventData } from './execTypes';

// ── clarify / user_input parsing ─────────────────────────────────────────────

/**
 * Sent verbatim as `user_input` when the user taps 跳过，开始任务 on the fallback
 * clarify card (ClarifyFallbackCard). A fixed Chinese control instruction (NOT
 * localized) so (a) the multilingual agent reliably proceeds with default
 * assumptions and (b) IntentRow can detect "skipped" by exact match regardless of
 * UI locale. The backend resumes opaquely (Command(resume=user_input)).
 */
export const CLARIFY_SKIP_SIGNAL = '跳过澄清，请基于合理的默认假设直接开始执行任务。';

/** One question page parsed from `user_input.data.params.tool_calls[].args`. */
export interface ClarifyQuestion {
    id: string;
    question: string;
    options: string[];
    multiple: boolean;
    /** Show this question only when the earlier question `id` was answered with `option`. */
    when?: { id: string; option: string };
}

/** Parsed clarify request; `questions` empty => fall back to a plain textarea. */
export interface ClarifyRequest {
    taskId: string;
    callReason: string;
    questions: ClarifyQuestion[];
    raw: ExecStepEventData;
}

/**
 * Defensive parse of a `user_input` event payload (fixture shape:
 * data.params.tool_calls[{id, name, args:{question, options}}]). Anything
 * unparseable degrades to a free-text question (legacy UserInput shape).
 */
export function parseClarifyRequest(data: ExecStepEventData): ClarifyRequest {
    const callReason = data.call_reason || data.params?.call_title || '';
    const toolCalls = Array.isArray(data.params?.tool_calls) ? data.params!.tool_calls : [];

    const questions: ClarifyQuestion[] = [];
    toolCalls.forEach((tc: any, idx: number) => {
        const args = tc?.args || {};
        const question = typeof args.question === 'string' ? args.question : typeof args.title === 'string' ? args.title : '';
        if (!question) return;
        // Options are plain strings. Checkpoints parked before the is_default
        // feature was removed may still carry {text, ...} objects, so extract the
        // text defensively; the text is both the display label and answer value.
        const rawOptions = Array.isArray(args.options) ? args.options : [];
        const options: string[] = [];
        rawOptions.forEach((o: any) => {
            if (typeof o === 'string') {
                options.push(o);
            } else if (o && typeof o === 'object' && typeof o.text === 'string') {
                options.push(o.text);
            }
        });
        const when = args.when;
        questions.push({
            id: String(tc?.id || `q_${idx}`),
            question,
            options,
            multiple: !!(args.multiple || args.multi_select || args.type === 'multi'),
            ...(typeof when?.id === 'string' && typeof when?.option === 'string'
                ? { when: { id: when.id, option: when.option } }
                : {}),
        });
    });

    // legacy interrupt shape (params.call_title / call_content) => single free-text question
    if (!questions.length && data.params?.call_content) {
        questions.push({ id: 'q_legacy', question: String(data.params.call_content), options: [], multiple: false });
    }

    return { taskId: data.task_id || '', callReason, questions, raw: data };
}

/**
 * The questions the user actually gets to see, in order: a question with `when`
 * shows only if the question it depends on was shown and its answer includes
 * `when.option`. Skipping or hiding a question therefore hides its follow-ups too.
 */
export function visibleClarifyQuestions(
    questions: ClarifyQuestion[],
    answers: Record<string, string[]>,
): ClarifyQuestion[] {
    const shown = new Set<string>();
    return questions.filter((q) => {
        const visible = !q.when || (shown.has(q.when.id) && (answers[q.when.id] || []).includes(q.when.option));
        if (visible) shown.add(q.id);
        return visible;
    });
}

/**
 * Compose the structured answer text submitted through user-input API. Only the
 * questions that were shown are included; the `question: answer` prefix depends
 * on the card's total question count, so IntentRow can pair lines by question text.
 */
export function composeClarifyAnswer(
    questions: ClarifyQuestion[],
    answers: Record<string, string[]>,
    skippedText: string,
): string {
    if (!questions.length) return answers.__free__?.join('') || '';
    return visibleClarifyQuestions(questions, answers)
        .map((q) => {
            const ans = answers[q.id];
            const text = ans && ans.length ? ans.join('、') : skippedText;
            return questions.length > 1 ? `${q.question}: ${text}` : text;
        })
        .join('\n');
}

/**
 * The newest UNANSWERED clarify (call_user_input) across a turn's session steps +
 * tasks (and legacy subtask children), or null when nothing is pending. This is
 * the precise "parked on an ask_user, waiting for the user's reply" signal: the
 * live WS keeps the top-level session status at Running during a park (park is
 * NOT a distinct live status — see reference notes), so an unanswered
 * call_user_input is what distinguishes "waiting for your reply" from "actively
 * executing". Shared by every carrier (ExecutionFlow / TaskTurnPanel / ChatView)
 * so the timeline clock freeze + the input's stop/await state stay in lockstep.
 */
export function findPendingUserInput(
    sessionSteps: ExecStepEventData[] | null | undefined,
    tasks: ReadonlyArray<{
        history?: ExecStepEventData[] | null;
        children?: ReadonlyArray<{ history?: ExecStepEventData[] | null }> | null;
    }> | null | undefined,
): ExecStepEventData | null {
    const entries: ExecStepEventData[] = [];
    (sessionSteps || []).forEach((s) => s?.step_type === 'call_user_input' && entries.push(s));
    (tasks || []).forEach((task) => {
        (task.history || []).forEach((h) => h?.step_type === 'call_user_input' && entries.push(h));
        (task.children || []).forEach((child) =>
            (child.history || []).forEach((h) => h?.step_type === 'call_user_input' && entries.push(h)),
        );
    });
    return [...entries].reverse().find((e) => !e.is_completed) || null;
}

/**
 * F004 (T050): map the pending question of a run (`ask_user` event, runStore)
 * to the step shape the card parses. Pure. The unified runtime has no task id:
 * the answer is the next message of the conversation.
 */
export function runQuestionToClarifyData(pending: RunAskUserData): ExecStepEventData {
    return {
        call_id: pending.call_id,
        task_id: '',
        step_type: 'call_user_input',
        call_reason: pending.reason || '',
        params: {
            tool_calls: (pending.questions || []).map((q, index) => ({
                id: q.id || `q_${index}`,
                name: 'ask_user',
                args: { question: q.question, options: q.options || [], multiple: !!q.multiple, when: q.when },
            })),
        },
    };
}
