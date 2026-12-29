/** F004 — arrival rank of the items of a run. Pure. */
import type { RunState } from './runStore';

/** Rank of the next text segment, thinking segment or tool call of `run`. */
export function nextOrder(run: Pick<RunState, 'textSegments' | 'thinking' | 'toolCalls'>): number {
    return run.textSegments.length + run.thinking.length + run.toolCalls.length;
}
