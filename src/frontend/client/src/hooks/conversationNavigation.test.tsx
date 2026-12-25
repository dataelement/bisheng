import type { ComponentType, PropsWithChildren } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { mainTextareaId } from '~/common';
import store from '~/store';
import type { TConversation } from '~/types/chat';
import { QueryKeys } from '~/types/chat';
import useNavigateToConvo from './Conversations/useNavigateToConvo';
import useNewConvo from './useNewConvo';

const { RecoilRoot, useRecoilState, useRecoilValue } = jest.requireActual<{
  RecoilRoot: ComponentType<PropsWithChildren>;
  useRecoilState: <T>(state: unknown) => [T, (value: T) => void];
  useRecoilValue: <T>(state: unknown) => T;
}>('recoil');

jest.mock('~/hooks/useLocalize', () => ({ __esModule: true, default: () => (key: string) => key }));

const row = (overrides: Partial<TConversation>) => ({
  conversationId: 'one',
  title: 'First chat',
  createdAt: '',
  updatedAt: '',
  ...overrides,
}) as TConversation;

function setup() {
  const queryClient = new QueryClient();
  const wrapper = ({ children }: PropsWithChildren) => (
    <QueryClientProvider client={queryClient}>
      <RecoilRoot>
        <MemoryRouter initialEntries={['/apps']}>{children}</MemoryRouter>
      </RecoilRoot>
    </QueryClientProvider>
  );
  const { result } = renderHook(() => {
    const { newConversation } = useNewConvo();
    const { navigateToConvo } = useNavigateToConvo();
    const [second, setSecond] = useRecoilState<TConversation | null>(store.conversationByIndex(1));
    const [, setKeys] = useRecoilState<(string | number)[]>(store.conversationKeysAtom);
    return {
      newConversation,
      navigateToConvo,
      setSecond,
      setKeys,
      second,
      current: useRecoilValue<TConversation | null>(store.conversationByIndex(0)),
      path: useLocation().pathname,
    };
  }, { wrapper });
  return { queryClient, result };
}

afterEach(() => {
  jest.useRealTimers();
  document.body.innerHTML = '';
});

it('starts a new conversation, clears the other ones and opens the new chat page', async () => {
  const { result } = setup();
  act(() => {
    result.current.setSecond(row({ conversationId: 'two' }));
    result.current.setKeys([0, 1]);
  });

  act(() => result.current.newConversation());

  expect(result.current.current).toMatchObject({
    conversationId: 'new',
    title: 'com_ui_new_chat',
  });
  expect(result.current.path).toBe('/c/new');
  await waitFor(() => expect(result.current.second).toBeNull());
  expect(result.current.current?.conversationId).toBe('new');
});

it('focuses the composer once after repeated new conversations', () => {
  jest.useFakeTimers();
  const textarea = document.createElement('textarea');
  textarea.id = mainTextareaId;
  document.body.append(textarea);
  const focus = jest.spyOn(textarea, 'focus');
  const { result } = setup();

  act(() => {
    result.current.newConversation();
    result.current.newConversation();
  });
  expect(focus).not.toHaveBeenCalled();
  act(() => { jest.advanceTimersByTime(150); });

  expect(focus).toHaveBeenCalledTimes(1);
});

it.each([
  [{ flowType: 20 }, '/linsight/one'],
  [{ flowType: 1, flowId: 'app' }, '/chat/one/app/1'],
  [{ flowType: 5, flowId: 'app' }, '/chat/one/app/5'],
  [{ flowType: 10, flowId: 'app' }, '/chat/one/app/10'],
  [{ flowType: 15 }, '/c/one'],
  [{}, '/c/one'],
  [{ conversationId: null }, '/c/new'],
])('opens the page that belongs to %j', (overrides, path) => {
  const { result } = setup();
  const conversation = row(overrides as Partial<TConversation>);

  act(() => result.current.navigateToConvo(conversation));

  expect(result.current.path).toBe(path);
  expect(result.current.current).toEqual(conversation);
});

it('invalidates the stored messages only on request', () => {
  const { queryClient, result } = setup();
  const stale = [{ messageId: 'old' }];
  queryClient.setQueryData([QueryKeys.messages, 'new'], stale);
  queryClient.setQueryData([QueryKeys.messages, 'one'], stale);

  act(() => result.current.navigateToConvo(row({})));
  expect(queryClient.getQueryData([QueryKeys.messages, 'new'])).toBe(stale);
  expect(queryClient.getQueryState([QueryKeys.messages, 'one'])?.isInvalidated).toBe(false);

  act(() => result.current.navigateToConvo(row({}), true));
  expect(queryClient.getQueryData([QueryKeys.messages, 'new'])).toEqual([]);
  expect(queryClient.getQueryState([QueryKeys.messages, 'one'])?.isInvalidated).toBe(true);
});

it('stays on the page when no conversation is given', () => {
  const { result } = setup();
  act(() => result.current.navigateToConvo(null));
  expect(result.current.path).toBe('/apps');
  expect(result.current.current).toBeNull();
});
