import type { ChatMessageType } from '~/@types/chat';
import { withAdvisorRuntimeStatus } from './advisorRuntimeStatus';

const question = { category: 'question', isSend: true, message: 'Synthetic question', end: true } as ChatMessageType;

it('ignores initialization without a user turn', () => {
  expect(withAdvisorRuntimeStatus([], 'completed')).toEqual([]);
});

it('updates one bounded receipt per turn and preserves failure across close/disconnect', () => {
  let rows = withAdvisorRuntimeStatus([question], 'processing');
  rows = withAdvisorRuntimeStatus(rows, 'processing');
  rows = withAdvisorRuntimeStatus(rows, 'failed');
  rows = withAdvisorRuntimeStatus(rows, 'completed');
  expect(rows).toHaveLength(2);
  expect(rows[1].message).toEqual({ status: 'failed' });
  const next = withAdvisorRuntimeStatus([...rows, question], 'processing');
  expect(next).toHaveLength(4);
  expect(next[3].message).toEqual({ status: 'processing' });
});
