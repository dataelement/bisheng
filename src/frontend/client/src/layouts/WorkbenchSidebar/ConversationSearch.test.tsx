import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { ConversationSearch } from './ConversationSearch';
import { SearchHistory } from '~/components/Conversations/SearchHistory';
import { locateConversation, searchConversations } from '~/api/conversationSearch';

jest.mock('~/api/conversationSearch', () => ({
  searchConversations: jest.fn(),
  locateConversation: jest.fn(),
}));
jest.mock('~/utils', () => ({ cn: (...values: string[]) => values.filter(Boolean).join(' ') }));
jest.mock('~/components/Chat/desktopEmbedding', () => ({ isDesktopEmbedded: () => false }));
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { id: 1, tenant_id: 2 } }),
  useLocalize: () => (key: string) => key,
}));
jest.mock('@bisheng/ui', () => ({ Tooltip: ({ children }: { children: React.ReactNode }) => children }));

function Screen() {
  const location = useLocation();
  return (
    <>
      <ConversationSearch onNavigate={() => undefined} />
      <output>{location.pathname}</output>
      <SearchHistory chatId="old" />
    </>
  );
}

it('opens from Ctrl+K, waits for composition, navigates and returns to live chat', async () => {
  const search = searchConversations as jest.Mock;
  search.mockResolvedValueOnce({ items: [], total: 0 }).mockResolvedValue({
    items: [{ chat_id: 'old', title: 'Plan', flow_type: 10, flow_id: 'flow', target: '15', snippet: 'A+B' }],
    total: 1,
  });
  (locateConversation as jest.Mock).mockResolvedValue({
    items: [{ id: '15', question: false, text: 'a+b here' }],
    older: null,
    newer: null,
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  const input = await screen.findByRole('combobox');
  expect(input).toHaveFocus();
  expect(screen.queryByRole('tab')).toBeNull();
  await screen.findByText('conversationSearch.recent');
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: 'A+B' } });
  expect(search).toHaveBeenCalledTimes(1);
  fireEvent.compositionEnd(input);
  await screen.findByText('Plan');
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByText('/app/old/flow/10');
  expect(await screen.findByText('a+b')).toHaveAttribute('data-search-match');
  fireEvent.click(screen.getByText('conversationSearch.latest'));
  await waitFor(() => expect(screen.queryByText('a+b')).toBeNull());
});

it('fills a tall viewport without a scroll event and stops on a repeated offset', async () => {
  jest.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(500);
  jest.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(500);
  const search = jest.mocked(searchConversations);
  search.mockImplementation(async (_, offset) => ({
    items: [{ chat_id: String(offset), title: `Offset ${offset}`, flow_type: 15, flow_id: '', updated: '' }],
    total: 21, next: 10, indexing: false,
  }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  await screen.findByText('Offset 10');
  fireEvent.scroll(screen.getByRole('listbox').parentElement!);
  expect(search.mock.calls.map(([, offset]) => offset)).toEqual([0, 10]);
});

it('scrolls beyond the first ten recent chats and stops after the last page', async () => {
  const search = jest.mocked(searchConversations);
  const items = Array.from({ length: 21 }, (_, index) => ({
    chat_id: String(index), title: `Chat ${index + 1}`, flow_type: 15, flow_id: '', updated: '',
  }));
  search.mockImplementation(async (_, offset) => ({
    items: items.slice(offset, offset + 10), total: items.length,
    next: offset + 10 < items.length ? offset + 10 : null, indexing: false,
  }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  await screen.findByText('Chat 10');
  const list = screen.getByRole('listbox').parentElement!;
  expect(list).toHaveClass('overflow-y-auto', 'overscroll-contain');
  expect(screen.getAllByRole('option')).toHaveLength(10);
  Object.defineProperties(list, { scrollHeight: { value: 800 }, clientHeight: { value: 200 } });
  fireEvent.scroll(list, { target: { scrollTop: 200 } });
  expect(search).toHaveBeenCalledTimes(1);
  fireEvent.scroll(list, { target: { scrollTop: 550 } });
  await screen.findByText('Chat 20');
  fireEvent.scroll(list, { target: { scrollTop: 600 } });
  await screen.findByText('Chat 21');
  fireEvent.scroll(list);
  expect(screen.getAllByRole('option')).toHaveLength(21);
  expect(search.mock.calls.map(([word, offset]) => [word, offset])).toEqual([['', 0], ['', 10], ['', 20]]);
});

it('keeps a history window while the live answer changes and pages in both directions', async () => {
  const locate = locateConversation as jest.Mock;
  locate
    .mockReset()
    .mockResolvedValueOnce({ items: [{ id: '4', text: 'hit' }], older: '4', newer: '4' })
    .mockResolvedValueOnce({ items: [{ id: '3', text: 'previous' }], older: null })
    .mockResolvedValueOnce({ items: [{ id: '5', text: 'next' }], newer: null });
  const start = {
    pathname: '/c/old',
    state: { searchHit: { chat: 'old', target: '4', keyword: 'hit', scope: '[2,1]' } },
  };
  const view = (answer: string) => (
    <MemoryRouter initialEntries={[start]}>
      <div>
        <SearchHistory chatId="old" />
        <div data-live-history="">{answer}</div>
      </div>
    </MemoryRouter>
  );
  const { rerender } = render(view('partial'));
  const node = (await screen.findByText('hit')).closest<HTMLElement>('.overflow-y-auto')!;
  Object.defineProperties(node, { scrollHeight: { value: 800 }, clientHeight: { value: 200 } });
  node.scrollTop = 20;
  fireEvent.scroll(node);
  await screen.findByText('previous');
  rerender(view('finished'));
  expect(node.scrollTop).toBe(20);
  node.scrollTop = 590;
  fireEvent.scroll(node);
  await screen.findByText('next');
  expect(locate.mock.calls.map((args) => args[2])).toEqual(['around', 'older', 'newer']);
  fireEvent.click(screen.getByText('conversationSearch.latest'));
  expect(screen.getByText('finished')).toBeVisible();
  expect(screen.queryByText('previous')).toBeNull();
});
