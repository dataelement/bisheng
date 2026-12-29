/**
 * F004 — answer text, thinking segments and tool calls of a run as the ordered
 * event log the answer bubble renders, the same shape a stored answer has. No React, no HTTP.
 *
 * The answer row is rebuilt for every delta of the run, so this is on the hot
 * path. Three rules keep a long answer cheap:
 *   - an event that changes none of the three arrays (plan, files, status)
 *     gets the list of the previous call: same array, nothing rebuilt;
 *   - a delta or a tool call frame replaces one segment or one call. Only that
 *     item gets a new event object; every other item keeps the object it had,
 *     so the bubbles of the other items do not render again;
 *   - the arrays are already in arrival order, so they are merged, not sorted.
 *
 * The caches are WeakMaps keyed by the store's own objects. They hold nothing
 * once the run state that owns those objects is gone.
 */
import type { AgentEvent } from '~/api/chatApi';
import type { RunState, RunToolCall, TextSegment, ThinkingSegment } from '~/store/runStore';

const textEvents = new WeakMap<TextSegment, AgentEvent>();
const thinkingEvents = new WeakMap<ThinkingSegment, AgentEvent>();
const toolCallEvents = new WeakMap<RunToolCall, AgentEvent>();
/** Key: `run.toolCalls`. Valid while the two other arrays are the ones it was built with. */
const eventLists = new WeakMap<
    RunToolCall[],
    { texts: TextSegment[]; thinking: ThinkingSegment[]; events: AgentEvent[] }
>();

function eventOfText(segment: TextSegment): AgentEvent {
    let event = textEvents.get(segment);
    if (!event) {
        event = { type: 'text', content: segment.text };
        textEvents.set(segment, event);
    }
    return event;
}

function eventOfThinking(segment: ThinkingSegment): AgentEvent {
    let event = thinkingEvents.get(segment);
    if (!event) {
        event = { type: 'thinking', content: segment.text };
        thinkingEvents.set(segment, event);
    }
    return event;
}

function eventOfToolCall(call: RunToolCall): AgentEvent {
    let event = toolCallEvents.get(call);
    if (!event) {
        const displayName = call.extraInfo?.display_name;
        const args =
            call.params && typeof call.params === 'object' && !Array.isArray(call.params)
                ? (call.params as Record<string, unknown>)
                : call.params == null
                  ? undefined
                  : { input: call.params };
        event = {
            type: 'tool_call',
            tool_call_id: call.callId,
            tool_name: call.name,
            ...(typeof displayName === 'string' && displayName ? { display_name: displayName } : {}),
            tool_type: call.stepType,
            ...(args ? { args } : {}),
            ...(call.output != null ? { results: call.output } : {}),
            inflight: call.status === 'running',
        };
        toolCallEvents.set(call, event);
    }
    return event;
}

/**
 * Text segments, thinking segments and tool calls of a run in arrival order.
 * A segment of white space only is left out: models write line breaks before a
 * tool call, and they must not split the steps around them. The returned array
 * and its items are shared between calls: callers must not change them.
 */
export function agentEventsOfRun(run: RunState): AgentEvent[] {
    const { textSegments: texts, thinking, toolCalls } = run;
    const cached = eventLists.get(toolCalls);
    if (cached && cached.thinking === thinking && cached.texts === texts) return cached.events;
    const rank = (items: Array<{ order: number }>, i: number) => (i < items.length ? items[i].order ?? 0 : Infinity);
    const events: AgentEvent[] = [];
    let x = 0;
    let t = 0;
    let c = 0;
    while (x < texts.length || t < thinking.length || c < toolCalls.length) {
        const next = Math.min(rank(thinking, t), rank(toolCalls, c), rank(texts, x));
        if (rank(thinking, t) === next) events.push(eventOfThinking(thinking[t++]));
        else if (rank(toolCalls, c) === next) events.push(eventOfToolCall(toolCalls[c++]));
        else {
            const segment = texts[x++];
            if (segment.text.trim()) events.push(eventOfText(segment));
        }
    }
    eventLists.set(toolCalls, { texts, thinking, events });
    return events;
}
