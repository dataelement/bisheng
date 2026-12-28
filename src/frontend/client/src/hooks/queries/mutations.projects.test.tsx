import type { ReactNode } from 'react';
import { act, renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useDeleteConversationMutation, useUpdateConversationMutation } from './mutations';

jest.mock('~/api/chat/data-service', () => ({
  updateConversation: jest.fn().mockResolvedValue({}),
  deleteConversation: jest.fn().mockResolvedValue({}),
}));
jest.mock('./queries', () => ({
  useConversationsInfiniteQuery: () => ({ refetch: jest.fn() }),
  useConversationTagsQuery: () => ({}),
}));

const listKey = ['chat-projects-conversations', 'account-a', 'project-one', ''];
const snapshotKey = ['chat-projects', 'account-a'];

function setup() {
  const client = new QueryClient();
  client.setQueryData(listKey, { pages: [], pageParams: [] });
  client.setQueryData(snapshotKey, { projects: [], memberships: [] });
  client.setQueryData(['allConversations'], { pages: [{ conversations: [], pageSize: 40 }], pageParams: [undefined] });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { client, wrapper };
}

it('refreshes project rows after a rename', async () => {
  const { client, wrapper } = setup();
  const { result } = renderHook(() => useUpdateConversationMutation('one'), { wrapper });
  await act(async () => { await result.current.mutateAsync({ conversationId: 'one', title: 'New name' } as never); });
  expect(client.getQueryState(listKey)?.isInvalidated).toBe(true);
});

it('refreshes project rows and membership after a delete', async () => {
  const { client, wrapper } = setup();
  const { result } = renderHook(() => useDeleteConversationMutation(), { wrapper });
  await act(async () => { await result.current.mutateAsync({ conversationId: 'one' } as never); });
  expect(client.getQueryState(listKey)?.isInvalidated).toBe(true);
  expect(client.getQueryState(snapshotKey)?.isInvalidated).toBe(true);
});
