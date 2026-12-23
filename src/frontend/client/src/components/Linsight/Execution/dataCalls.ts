import { toDataCall, type DataCall } from '~/components/Chat/DataAnswer/queryResult';
import type { ExecStepEventData } from './execTypes';
import { mergeStepFrames } from './stepTree';

/** `query_data` calls of a run, in order, including those its subagents made (F017). */
export function collectDataCalls(...histories: (ExecStepEventData[] | null | undefined)[]): DataCall[] {
    return histories.flatMap((history) => mergeStepFrames(history))
        .filter((step) => step.name === 'query_data' && !step.running && step.output)
        .map((step) => toDataCall(step.params, step.output));
}
