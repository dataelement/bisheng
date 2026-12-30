import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
jest.mock('@bisheng/ui', () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => children,
  Button: ({ children, onClick, disabled }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button type="button" onClick={onClick} disabled={disabled}>{children}</button>
  ),
}));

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
  search.mockResolvedValueOnce({ items: [{ chat_id: 'recent', title: 'Recent', flow_type: 15 }], total: 1 }).mockResolvedValue({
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
  expect(screen.getByRole('listbox').nextElementSibling).toHaveClass('opacity-0');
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

it.each(['wheel', 'touch'])('only pages keyword results on a downward %s gesture when the list fits', async (gesture) => {
  jest.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(500);
  jest.spyOn(Element.prototype, 'scrollHeight', 'get').mockReturnValue(500);
  const search = jest.mocked(searchConversations);
  search.mockImplementation(async (_, offset) => ({
    items: Array.from({ length: 20 }, (_, i) => ({
      chat_id: String(offset + i), title: `Chat ${offset + i + 1}`, flow_type: 15, flow_id: '', updated: '',
    })),
    total: 41, next: 20, indexing: false,
  }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  await screen.findByText('Chat 20');
  const list = screen.getByRole('listbox').parentElement!;
  fireEvent.wheel(list, { deltaY: -20 });
  expect(search).toHaveBeenCalledTimes(1);
  expect(screen.getAllByRole('option')).toHaveLength(20);
  const scrollDown = () => {
    if (gesture === 'wheel') {
      fireEvent.wheel(list, { deltaY: 20 });
    } else {
      const start = { clientX: 40, clientY: 200 };
      fireEvent.touchStart(list, { touches: [start], changedTouches: [start] });
      fireEvent.touchEnd(list, { touches: [], changedTouches: [{ clientX: 40, clientY: 100 }] });
    }
  };
  scrollDown();
  expect(search).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'Chat' } });
  await screen.findByText('conversationSearch.count');
  scrollDown();
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(40));
  // A repeated cursor must not trigger another request.
  scrollDown();
  expect(search.mock.calls.map(([word, offset]) => [word, offset])).toEqual([['', 0], ['Chat', 0], ['Chat', 20]]);
});

it('stops at twenty recent chats and only appends pages after a search', async () => {
  jest.spyOn(Element.prototype, 'clientHeight', 'get').mockReturnValue(200);
  jest.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(function (this: Element) {
    return this.querySelectorAll('[role=option]').length * 44;
  });
  const search = jest.mocked(searchConversations);
  const items = Array.from({ length: 41 }, (_, index) => ({
    chat_id: String(index), title: `Chat ${index + 1}`, flow_type: 15, flow_id: '', updated: '',
  }));
  search.mockImplementation(async (_, offset) => {
    const end = offset + 20;
    return { items: items.slice(offset, end), total: items.length, next: end < items.length ? end : null, indexing: false };
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  await screen.findByText('Chat 20');
  const list = screen.getByRole('listbox').parentElement!;
  expect(list).toHaveClass('overflow-y-auto', 'overscroll-contain');
  expect(screen.getAllByRole('option')).toHaveLength(20);
  const fade = () => screen.getByRole('listbox').nextElementSibling;
  expect(fade()).toHaveClass('pointer-events-none', 'opacity-100');
  expect(fade()).toHaveAttribute('aria-hidden', 'true');
  const scrollToEnd = () => fireEvent.scroll(list, { target: { scrollTop: list.scrollHeight - list.clientHeight } });
  const input = screen.getByRole('combobox');
  scrollToEnd();
  expect(fade()).toHaveClass('opacity-0');
  fireEvent.scroll(list, { target: { scrollTop: 0 } });
  expect(fade()).toHaveClass('opacity-100');
  fireEvent.change(input, { target: { value: '   ' } });
  for (let index = 0; index < 21; index++) fireEvent.keyDown(input, { key: 'ArrowDown' });
  expect(input).toHaveAttribute('aria-activedescendant', 'hit-19');
  expect(search).toHaveBeenCalledTimes(1);
  fireEvent.change(input, { target: { value: 'Chat' } });
  await screen.findByText('conversationSearch.count');
  fireEvent.scroll(list, { target: { scrollTop: list.scrollHeight - list.clientHeight - 10 } });
  expect(search).toHaveBeenCalledTimes(2);
  scrollToEnd();
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(40));
  expect(fade()).toHaveClass('opacity-100');
  scrollToEnd();
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(41));
  scrollToEnd();
  expect(fade()).toHaveClass('opacity-0');
  expect(search.mock.calls.map(([word, offset]) => [word, offset])).toEqual([
    ['', 0], ['Chat', 0], ['Chat', 20], ['Chat', 40],
  ]);
});

it('retries only the failed page without losing results or the scroll position', async () => {
  const search = jest.mocked(searchConversations);
  const items = Array.from({ length: 41 }, (_, i) => ({
    chat_id: String(i), title: `Plan ${i + 1}`, flow_type: 15, flow_id: '', updated: '',
  }));
  const page = (start: number, next: number | null) => ({
    items: items.slice(start, start + 20), total: items.length, next, indexing: false,
  });
  search.mockReset()
    .mockRejectedValueOnce(new Error('recent unavailable'))
    .mockResolvedValueOnce(page(0, 20))
    .mockResolvedValueOnce(page(0, 20))
    .mockRejectedValueOnce(new Error('page two unavailable'))
    .mockResolvedValueOnce(page(20, 40))
    .mockRejectedValueOnce(new Error('page three unavailable'))
    .mockResolvedValueOnce(page(0, 20));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  fireEvent.click(await screen.findByText('conversationSearch.retry'));
  await screen.findByText('conversationSearch.recent');
  const input = screen.getByRole('combobox');
  fireEvent.change(input, { target: { value: 'Plan' } });
  await screen.findByText('conversationSearch.count');
  const list = screen.getByRole('listbox').parentElement!;
  Object.defineProperties(list, {
    scrollHeight: { get: () => list.querySelectorAll('[role=option]').length * 44 },
    clientHeight: { value: 200 },
  });
  const scrollToEnd = () => fireEvent.scroll(list, { target: { scrollTop: list.scrollHeight - list.clientHeight } });
  scrollToEnd();
  const retry = await screen.findByRole('button', { name: 'conversationSearch.loadError' });
  expect(screen.getAllByRole('option')).toHaveLength(20);
  expect(list.scrollTop).toBe(680);
  scrollToEnd();
  expect(search).toHaveBeenCalledTimes(4);
  fireEvent.click(retry);
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(40));
  expect(list.scrollTop).toBe(680);
  expect(screen.queryByText('conversationSearch.loadError')).toBeNull();
  scrollToEnd();
  await screen.findByText('conversationSearch.loadError');
  fireEvent.change(input, { target: { value: '' } });
  await screen.findByText('conversationSearch.recent');
  expect(screen.queryByText('conversationSearch.loadError')).toBeNull();
  expect(screen.getAllByRole('option')).toHaveLength(20);
  expect(list.scrollTop).toBe(0);
  expect(search.mock.calls.map(([word, offset]) => [word, offset])).toEqual([
    ['', 0], ['', 0], ['Plan', 0], ['Plan', 20], ['Plan', 20], ['Plan', 40], ['', 0],
  ]);
});

it('resets pagination on clear, dismisses on outside click and opens the selected chat', async () => {
  const search = jest.mocked(searchConversations);
  const items = Array.from({ length: 31 }, (_, i) => ({
    chat_id: String(i), title: `Result ${i}`, flow_type: 15, flow_id: '', updated: '',
  }));
  search.mockImplementation(async (_, offset) => {
    const end = offset + 20;
    return { items: items.slice(offset, end), total: items.length, next: end < items.length ? end : null, indexing: false };
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Screen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const open = () => fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
  open();
  const input = await screen.findByRole('combobox');
  expect(input).toHaveFocus();
  await screen.findByText('Result 19');
  expect(screen.getAllByRole('option')).toHaveLength(20);
  fireEvent.change(input, { target: { value: 'Result' } });
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(20));
  const list = screen.getByRole('listbox').parentElement!;
  Object.defineProperties(list, { scrollHeight: { value: 900 }, clientHeight: { value: 300 } });
  fireEvent.scroll(list, { target: { scrollTop: 600 } });
  await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(31));
  fireEvent.change(input, { target: { value: '' } });
  await screen.findByText('conversationSearch.recent');
  expect(screen.getAllByRole('option')).toHaveLength(20);
  expect(screen.getByText('Result 19')).toBeVisible();
  expect(screen.queryByText('Result 20')).toBeNull();
  expect(list.scrollTop).toBe(0);
  fireEvent.scroll(list, { target: { scrollTop: 600 } });
  expect(screen.getAllByRole('option')).toHaveLength(20);
  expect(search.mock.calls.map(([word, offset]) => [word, offset])).toEqual([
    ['', 0], ['Result', 0], ['Result', 20], ['', 0],
  ]);
  fireEvent.pointerDown(document.body);
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  open();
  fireEvent.click(await screen.findByText('Result 2'));
  await screen.findByText('/c/2');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('debounces the final keyword for 300 ms, shows the empty state and closes on Escape', async () => {
  jest.useFakeTimers();
  try {
    const search = jest.mocked(searchConversations);
    search.mockResolvedValue({ items: [], total: 0, next: null, indexing: false });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <Screen />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'conversationSearch.label' }));
    const input = await screen.findByRole('combobox');
    expect(input).toHaveFocus();
    expect(await screen.findByText('conversationSearch.empty')).toBeVisible();
    expect(screen.getByRole('listbox').nextElementSibling).toBeNull();
    fireEvent.change(input, { target: { value: 'pla' } });
    act(() => jest.advanceTimersByTime(200));
    fireEvent.change(input, { target: { value: 'plan' } });
    act(() => jest.advanceTimersByTime(299));
    expect(search).toHaveBeenCalledTimes(1);
    act(() => jest.advanceTimersByTime(1));
    expect(search.mock.calls.map(([word, offset]) => [word, offset])).toEqual([['', 0], ['plan', 0]]);
    expect(await screen.findByText('conversationSearch.empty')).toBeVisible();
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  } finally {
    jest.useRealTimers();
  }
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
