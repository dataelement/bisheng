/**
 * ToolRowLite — task-mode tool / knowledge step row, isomorphic to the daily /c
 * ToolCallDisplay verb-phrase language but built on the shared task-mode
 * primitives (CollapsibleTimelineItem + TimelineRail). It does NOT import or
 * touch any Chat/Messages component — the verb-phrase map and detail-text tokens
 * are copied here (the North Star `BUILTIN_TOOL_I18N` is not exported).
 *
 * Header: a verb phrase ("已联网搜索" / "已检索知识" / "已写入文件" / "已更新任务清单"
 * / "已使用 X"), running → "正在调用 X" with a spinner rail. Expanded body keeps
 * the existing input/output sections (no MergedStep→AgentToolCall adapter, so a
 * bare-string output never degrades into a single result chip).
 */
import { ChatErrorCard } from '~/components/ChatErrorCard';
import { parseFailureInfo } from '~/utils/failureInfo';
import { Outlined } from 'bisheng-icons';
import { memo, useState, type FC } from 'react';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';
import { parseQueryResult, QueryDetail, toDataCall } from '~/components/Chat/DataAnswer';
import { DATA_SOURCE_STEP_I18N, toolCallDisplayName } from '@bisheng/chat/steps';
import CollapsibleTimelineItem from './CollapsibleTimelineItem';
import { ACCENT, BODY, MUTED } from './execTokens';
import { detailTextCls, formatStepParams, stepTypeIcon } from './StepRow';
import { mergedStepRenderEqual, type MergedStep } from './stepUtils';
import { isMemoryToolEvent } from '~/api/memory';
import { MemorySearchHits } from '~/components/Memory/MemorySearchHits';
import { describeMemoryStep, memoryStepLabel, mergeMemorySearchSteps } from '~/components/Memory/memoryStep';

export interface ToolRowLiteProps {
    step: MergedStep;
    /** F132: further memory searches fired right after `step`, shown as this one row. */
    memorySearches?: MergedStep[];
}

/**
 * Verb-phrase map copied from the North Star ToolCallDisplay (BUILTIN_TOOL_I18N
 * is not exported there). Built-in tools resolve to a finished verb phrase; any
 * other tool falls through to "已使用 {name}". Keyed by lowercased tool name so
 * both `search_knowledge_base` and `search_knowledge_bases` resolve.
 */
const TOOL_VERB_I18N: Record<string, string> = {
    web_search: 'shared:run_steps.state_web_search_done',
    web_fetch: 'shared:run_steps.state_web_fetch_done',
    search_knowledge_base: 'shared:run_steps.state_knowledge_done',
    search_knowledge_bases: 'shared:run_steps.state_knowledge_done',
    list_knowledge_bases: 'shared:run_steps.state_knowledge_list_done',
    write_file: 'shared:run_steps.state_write_file_done',
    write_todos: 'shared:run_steps.state_write_todos_done',
};

/** Detail text class (color applied via the Body token at the call site). */
const DETAIL_TEXT = 'whitespace-pre-wrap break-words text-xs leading-5';

/**
 * Recolor stepTypeIcon's glyph to Ink (#1D2129) so the sub-task leading icon
 * matches the top-level DeepStepGroup / blue-box StepRow glyph. stepTypeIcon
 * hardcodes text-[#333]; this arbitrary descendant selector overrides the inner
 * svg color without editing StepRow.
 */
const INK_GLYPH = '[&>svg]:text-text-1';

/** Resolve the running / finished verb-phrase title for a tool step. */
function resolveTitle(step: MergedStep, localize: ReturnType<typeof useLocalize>): string {
    const key = (step.name || '').toLowerCase();
    const dataStep = DATA_SOURCE_STEP_I18N[key];
    if (dataStep) return localize(step.running ? dataStep.running : dataStep.done);
    const name = toolCallDisplayName(step.name || localize('shared:run_steps.generic_fallback'));
    const verb = TOOL_VERB_I18N[key];
    if (step.running) {
        // Mirror ToolCallDisplay inflight phrasing; verb maps are past-tense, so
        // running steps use the generic "Calling X" form with the display name.
        return localize('shared:run_steps.state_tool_running', { name });
    }
    if (verb) return localize(verb);
    // Fallback: "Used {name}" (North Star generic-tool phrasing).
    return localize('shared:run_steps.state_tool_done', { name });
}

const ToolRowLiteBase: FC<ToolRowLiteProps> = ({ step, memorySearches }) => {
    const localize = useLocalize();
    // Default COLLAPSED to a single verb-phrase line (入参/结果 on demand). The
    // parent group already stays expanded while it's the active episode; keeping
    // each tool row as one quiet line stops the expanded group from becoming a wall
    // of streamed tool output and removes the only remaining in-group height churn
    // (a row auto-expanding the moment its output streamed in). Row-level open is
    // local; the parent DeepStepGroup owns the group-level fold.
    const [open, setOpen] = useState<boolean>(false);

    // F132: a memory tool step (already redacted server-side) says what it did and
    // never shows its input/output; a finished search with hits, or a finished
    // remember/correct, opens to list its items.
    const isMemoryStep = isMemoryToolEvent({ tool_name: step.name, args: step.params, results: step.output });
    const memoryStep = isMemoryStep
        ? mergeMemorySearchSteps(
              [step, ...(memorySearches ?? [])].map((s) =>
                  describeMemoryStep({ tool_name: s.name, args: s.params, results: s.output, inflight: s.running }),
              ),
          )
        : null;
    const memoryHits = memoryStep?.state === 'done' ? memoryStep.itemIds : [];
    const paramsText = isMemoryStep ? '' : formatStepParams(step.params);
    const hasDetails = isMemoryStep
        ? memoryHits.length > 0
        : !!(parseFailureInfo(step.extraInfo?.failure_info) || step.callReason || paramsText || step.output);

    const dataResult = open && step.name === 'query_data' && step.output
        ? parseQueryResult(toDataCall(step.params, step.output)) : null;
    const title = memoryStep ? memoryStepLabel(memoryStep, localize) : resolveTitle(step, localize);
    // Unified icon system (§1.3): running → Accent Loading spinner; done →
    // stepTypeIcon recolored to Ink via the descendant selector. Open-aware:
    // the spinner shows only while COLLAPSED + running; once expanded the node
    // reverts to its own glyph (the running child below carries the live state).
    const icon = step.running && !(hasDetails && open)
        ? <Outlined.Loading size={16} className="animate-spin" style={{ color: ACCENT }} />
        : <span className={cn('flex', INK_GLYPH)}>{stepTypeIcon(step.name)}</span>;

    // A memory search called without a query searched nothing: no row.
    if (memoryStep?.state === 'skipped') return null;

    return (
        <CollapsibleTimelineItem
            icon={icon}
            label={title}
            streaming={step.running}
            // Non-collapsible rows still render the rail/title; clicking is a
            // no-op when there is no detail to reveal.
            open={hasDetails && open}
            collapsible={hasDetails}
            onToggle={(next) => hasDetails && setOpen(next)}
        >
            {!isMemoryStep && parseFailureInfo(step.extraInfo?.failure_info) && <ChatErrorCard failureInfo={step.extraInfo?.failure_info} />}
            {memoryHits.length > 0 && (
                <div className="mt-1">
                    <MemorySearchHits itemIds={memoryHits} />
                </div>
            )}
            {!isMemoryStep && step.callReason && <p className={DETAIL_TEXT} style={{ color: BODY }}>{step.callReason}</p>}
            {dataResult && <QueryDetail query={dataResult} />}
            {!dataResult && paramsText && (
                <div className="mt-1">
                    <p className="text-xs font-medium" style={{ color: MUTED }}>{localize('com_linsight_step_input')}</p>
                    <p className={cn(detailTextCls, 'max-h-40 overflow-y-auto')} style={{ color: BODY }}>{paramsText}</p>
                </div>
            )}
            {!dataResult && !isMemoryStep && step.output && (
                <div className="mt-1">
                    <p className="text-xs font-medium" style={{ color: MUTED }}>{localize('com_linsight_step_output')}</p>
                    <p className={cn(DETAIL_TEXT, 'max-h-40 overflow-y-auto')} style={{ color: BODY }}>{step.output}</p>
                </div>
            )}
        </CollapsibleTimelineItem>
    );
};

ToolRowLiteBase.displayName = 'ToolRowLite';

/**
 * React.memo comparator. ExecutionTimeline rebuilds the node tree (fresh MergedStep
 * objects) on every WS frame, so within the active group each thinking-delta frame
 * would otherwise re-render every sibling tool row even though none of them changed.
 * Delegates to mergedStepRenderEqual — the shared "did this step change?" predicate
 * (also used by DeepStepGroup's gate) so the two memo comparators can't drift.
 */
export function toolRowLitePropsEqual(prev: ToolRowLiteProps, next: ToolRowLiteProps): boolean {
    const a = prev.memorySearches ?? [];
    const b = next.memorySearches ?? [];
    return (
        mergedStepRenderEqual(prev.step, next.step) &&
        a.length === b.length &&
        a.every((s, i) => mergedStepRenderEqual(s, b[i]))
    );
}

const ToolRowLite = memo(ToolRowLiteBase, toolRowLitePropsEqual);
ToolRowLite.displayName = 'ToolRowLite';

// Exported both ways: the Execution primitives (CollapsibleTimelineItem etc.)
// use default exports, while ExecutionTimeline imports a named member. Provide
// both so either consumer compiles without cross-file churn.
export { ToolRowLite };
export default ToolRowLite;
