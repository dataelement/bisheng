import { act, renderHook, waitFor } from '@testing-library/react';

let mockDesktop = true;
jest.mock('~/components/Chat/desktopEmbedding', () => ({ isDesktopEmbedded: () => mockDesktop }));

/** A freshly loaded page: the hook remembers a refusal until then. */
const load = (state: PermissionState) => {
  const status = Object.assign(new EventTarget(), { state });
  const query = jest.fn().mockResolvedValue(status);
  Object.defineProperty(navigator, 'permissions', { configurable: true, value: { query } });
  let hook: typeof import('./useMicrophoneBlocked') | undefined;
  jest.isolateModules(() => {
    jest.doMock('react', () => react);
    hook = jest.requireActual<typeof import('./useMicrophoneBlocked')>('./useMicrophoneBlocked');
  });
  return { status, query, useMicrophoneBlocked: hook!.useMicrophoneBlocked };
};
const react = jest.requireActual<typeof import('react')>('react');

beforeEach(() => { mockDesktop = true; });

it('is blocked while the desktop app denies the microphone, and follows a change', async () => {
  const { status, useMicrophoneBlocked } = load('denied');
  const { result } = renderHook(() => useMicrophoneBlocked());
  await waitFor(() => expect(result.current.blocked).toBe(true));
  status.state = 'granted';
  act(() => { status.dispatchEvent(new Event('change')); });
  expect(result.current.blocked).toBe(false);
});

it('believes a refusal over what the desktop app reports, for every later button', async () => {
  const { useMicrophoneBlocked } = load('granted');
  const { result } = renderHook(() => useMicrophoneBlocked());
  expect(result.current.blocked).toBe(false);
  act(() => result.current.reportRefused());
  expect(result.current.blocked).toBe(true);
  expect(renderHook(() => useMicrophoneBlocked()).result.current.blocked).toBe(true);
});

it('leaves a browser alone', () => {
  mockDesktop = false;
  const { query, useMicrophoneBlocked } = load('denied');
  const { result } = renderHook(() => useMicrophoneBlocked());
  act(() => result.current.reportRefused());
  expect(query).not.toHaveBeenCalled();
  expect(result.current.blocked).toBe(false);
});
