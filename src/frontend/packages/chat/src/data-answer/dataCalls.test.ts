import type { ChatMessage } from '../core';
import { dataCallsByAnswer } from './dataCalls';
import { expect, it } from 'vitest';

const row = (key: string, kind: string, payload = {}) => ({ key, kind, final: true, payload }) as unknown as ChatMessage;
const query = (sql: string) => row(sql, 'run', { tool_key: 'query_data', input_str: JSON.stringify({ sql }), output: 'rows' });

it('gives an answer only the queries of its own turn', () => {
  const byAnswer = dataCallsByAnswer([
    row('q1', 'user'), query('one'), row('a1', 'answer'),
    row('q2', 'user'), row('a2', 'answer'),
    row('q3', 'user'), row('t', 'run', { tool_key: 'web_search', output: 'x' }), query('two'), query('three'), row('a3', 'answer'),
  ]);
  expect([...byAnswer].map(([key, calls]) => [key, calls.map((call) => call.sql)])).toEqual([['a1', ['one']], ['a3', ['two', 'three']]]);
});
