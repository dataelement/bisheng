import { act, renderHook } from '@testing-library/react';
import type { ProcessState } from '~/components/zhgyl/businessTimeline';
import useMediaQuery from '~/hooks/useMediaQuery';
import { useAdvisorProgressPlayback } from './useAdvisorProgressPlayback';

jest.mock('~/hooks/useMediaQuery', () => ({ __esModule: true, default: jest.fn() }));

const frame = (phase: string, finished = false): ProcessState => ({
  id: 'turn', scene: 'transport', phase, finished, nodes: [], seen: new Set(),
});
const scope = frame('accepted');
const execution = frame('executing');
const success = frame('completed', true);

beforeEach(() => {
  jest.useFakeTimers();
  jest.mocked(useMediaQuery).mockReturnValue(false);
});
afterEach(() => jest.useRealTimers());

test('paints buffered execution before letting a batched answer render', () => {
  const { result } = renderHook(() => useAdvisorProgressPlayback('live', [scope, execution, success]));
  expect(result.current).toEqual({ state: scope, settled: false });
  act(() => jest.advanceTimersByTime(480));
  expect(result.current).toEqual({ state: execution, settled: false });
  act(() => jest.advanceTimersByTime(480));
  expect(result.current).toEqual({ state: success, settled: true });
});

test('only plays received frames and does not add another wait after a long request', () => {
  const { result, rerender } = renderHook(({ frames }) => useAdvisorProgressPlayback('live', frames), {
    initialProps: { frames: [scope] },
  });
  act(() => jest.advanceTimersByTime(5000));
  expect(result.current.state).toBe(scope);
  rerender({ frames: [scope, execution] });
  act(() => jest.advanceTimersByTime(0));
  expect(result.current.state).toBe(execution);
  jest.mocked(useMediaQuery).mockReturnValue(true);
  rerender({ frames: [scope, execution, success] });
  expect(result.current).toEqual({ state: success, settled: true });
});

test('cancels an outgoing turn’s timer when a different turn replaces it', () => {
  const { result, rerender } = renderHook(({ key, frames }) => useAdvisorProgressPlayback(key, frames), {
    initialProps: { key: 'old', frames: [scope, execution] },
  });
  act(() => jest.advanceTimersByTime(400));
  rerender({ key: 'new', frames: [scope, execution] });
  act(() => jest.advanceTimersByTime(80));
  expect(result.current.state).toBe(scope);
  act(() => jest.advanceTimersByTime(400));
  expect(result.current.state).toBe(execution);
});
