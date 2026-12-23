import { collectDataCalls } from './dataCalls';
import type { ExecStepEventData } from './execTypes';

const frame = (call_id: string, status: string, name = 'query_data', output = 'rows') =>
    ({ call_id, status, name, step_type: 'tool_call', params: { sql: `SELECT ${call_id}` }, output }) as unknown as ExecStepEventData;

it('collects finished queries of the session and its tasks, in order', () => {
    const calls = collectDataCalls(
        [frame('a', 'start'), frame('a', 'end'), frame('other', 'end', 'web_search')], undefined, [frame('b', 'end'), frame('c', 'start')],
    );
    expect(calls.map((call) => call.sql)).toEqual(['SELECT a', 'SELECT b']);
});
