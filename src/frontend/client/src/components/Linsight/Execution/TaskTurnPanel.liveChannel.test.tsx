/**
 * F004 (T061): the inline task turn has no live channel of its own. It only
 * shows what is stored, on the conversation page and on a share page.
 */
import { act, render } from '@testing-library/react';
import { useRunStore, type RunEvent } from '~/store/runStore';
import { TaskTurnRetryContext } from '~/components/Chat/runPageContext';
import { TaskTurnPanel } from './TaskTurnPanel';

const mockGetLinsight = jest.fn();
const mockReconcile = jest.fn();
const mockSocket = jest.fn();
let mockOnRetry: (() => void | Promise<void>) | undefined;
let mockTransient = true;
let mockQueueCards = 0;
let mockQueueCancel: boolean | undefined;
const mockQueuePolling = jest.fn();

jest.mock('~/api/linsight', () => ({ getLinsightSessionVersionList: jest.fn(), getLinsightTaskList: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/hooks/useAutoScroll', () => ({ useAutoScroll: jest.fn() }));
jest.mock('~/hooks/useLinsightManager', () => ({ useLinsightManager: () => ({
    getLinsight: mockGetLinsight,
    switchAndUpdateLinsight: jest.fn(),
    updateLinsight: jest.fn(),
    reconcileLinsightFromServer: mockReconcile,
}) }));
jest.mock('~/hooks/Websocket', () => ({ useLinsightWebSocket: mockSocket }));
jest.mock('~/hooks/useLinsightQueuePolling', () => ({
    useLinsightQueuePolling: (...args: unknown[]) => mockQueuePolling(...args),
}));
let mockRouteParams: Record<string, string> = {};
jest.mock('react-router-dom', () => ({ useParams: () => mockRouteParams }));
jest.mock('~/store/linsight', () => ({
    SopStatus: { NotStarted: 'not_started', Running: 'running', Stoped: 'stoped', completed: 'completed' },
}));
jest.mock('lucide-react', () => ({ OctagonX: () => null }));
jest.mock('~/components/ChatErrorCard', () => ({
    isTransientErrorType: () => mockTransient,
    ChatErrorCard: ({ onRetry }: { onRetry?: () => void }) => { mockOnRetry = onRetry; return null; },
}));
jest.mock('~/components/Linsight/Artifacts/ResultSection', () => ({ ResultSection: () => null }));
jest.mock('./AnswerFallback', () => ({ AnswerFallback: () => null }));
jest.mock('./BreathingRow', () => ({ BreathingRow: () => null }));
jest.mock('./ClarifyCard', () => ({ ClarifyCard: () => <div data-testid="clarify-card" /> }));
jest.mock('./ExecutionTimeline', () => ({ ExecutionTimeline: () => null }));
jest.mock('./QueueCard', () => ({
    QueueCard: (props: { onCancel?: () => void }) => {
        mockQueueCards += 1;
        mockQueueCancel = Boolean(props.onCancel);
        return null;
    },
}));
jest.mock('./ResultPanel', () => ({ ResultPanel: () => null }));
jest.mock('./TaskStepRow', () => ({ TaskStepRow: () => null }));
jest.mock('./taskTurnLoad', () => ({ useReportTaskTurnLoadFailed: () => jest.fn() }));
jest.mock('./stepUtils', () => ({
    findPendingUserInput: (steps: Array<{ pending?: boolean }>) => steps.find((s) => s.pending) ?? null,
    hasRenderableTimeline: () => false,
    isTaskRunning: () => false,
    isTaskStarted: () => true,
    splitSessionPseudoTask: (tasks: unknown[], sessionSteps: unknown[]) => ({ tasks, sessionSteps }),
}));

const parked = { status: 'running', question: 'q', tasks: [], sessionSteps: [{ pending: true }], file_list: [], queueCount: 0 };
const queued = { status: 'running', question: 'q', tasks: [], sessionSteps: [], file_list: [], queueCount: 2 };
const failed = { ...parked, status: 'stoped', sessionSteps: [], taskError: 'boom', taskErrorInfo: { error_type: 'rate_limit' } };

beforeEach(() => {
    jest.clearAllMocks();
    jest.useFakeTimers();
    mockOnRetry = undefined;
    mockTransient = true;
    mockQueueCards = 0;
    mockQueueCancel = undefined;
    mockRouteParams = {};
    mockReconcile.mockResolvedValue(false);
    act(() => useRunStore.setState({ conversations: {} }));
});
afterEach(() => {
    jest.useRealTimers();
});

describe('share page', () => {
    it('shows a waiting turn as stored and never asks for its queue position', () => {
        mockRouteParams = { token: 'share-1' };
        mockGetLinsight.mockReturnValue(queued);
        render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        expect(mockQueueCards).toBe(0);
        expect(mockQueuePolling).toHaveBeenLastCalledWith('sv1', false);
        expect(mockSocket).not.toHaveBeenCalled();
    });

    it('never asks the server for the final state of a turn stored as running', async () => {
        mockRouteParams = { token: 'share-1' };
        mockGetLinsight.mockReturnValue(queued);
        render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        await act(async () => { jest.advanceTimersByTime(20000); });
        expect(mockReconcile).not.toHaveBeenCalled();
    });
});

describe('conversation page', () => {
    it('opens no task WebSocket and never offers an answer card, or a retry outside a retry provider', () => {
        mockGetLinsight.mockReturnValue(parked);
        const view = render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        expect(view.queryByTestId('clarify-card')).toBeNull();
        mockGetLinsight.mockReturnValue(queued);
        render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        // AC-36: a stored turn that still waits shows its place; the page's own
        // stop control cancels it, so the card offers no cancel button.
        expect(mockQueueCards).toBe(1);
        expect(mockQueueCancel).toBe(false);
        expect(mockQueuePolling).toHaveBeenLastCalledWith('sv1', true);
        mockGetLinsight.mockReturnValue(failed);
        render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        expect(mockOnRetry).toBeUndefined();
        expect(mockSocket).not.toHaveBeenCalled();
    });

    describe('retry of a failed turn (design §7 item 15)', () => {
        const renderWithRetry = (retry: jest.Mock | null, turn: unknown = failed) => {
            mockGetLinsight.mockReturnValue(turn);
            return render(
                <TaskTurnRetryContext.Provider value={retry}>
                    <TaskTurnPanel versionId="sv1" conversationId="c1" />
                </TaskTurnRetryContext.Provider>,
            );
        };

        it('sends the question of the turn again through the page send entry, not the task channel', async () => {
            const retry = jest.fn().mockResolvedValue(true);
            renderWithRetry(retry);
            expect(mockOnRetry).toBeDefined();
            await act(async () => { await mockOnRetry?.(); });
            expect(retry).toHaveBeenCalledTimes(1);
            expect(retry).toHaveBeenCalledWith('q');
            expect(mockSocket).not.toHaveBeenCalled();
        });

        it('ignores a second click while the first retry is being sent', async () => {
            let finish: ((accepted: boolean) => void) | undefined;
            const retry = jest.fn(() => new Promise<boolean>((resolve) => { finish = resolve; }));
            renderWithRetry(retry);
            let first: void | Promise<void>;
            act(() => { first = mockOnRetry?.(); });
            await act(async () => { await mockOnRetry?.(); });
            expect(retry).toHaveBeenCalledTimes(1);
            await act(async () => { finish?.(true); await first; });
        });

        it('is not offered while the conversation has a run in progress', () => {
            act(() => {
                useRunStore.getState().applyEvent('c1', { type: 'run_started', run_id: 'r1', data: {} } as RunEvent, '1-1');
            });
            renderWithRetry(jest.fn());
            expect(mockOnRetry).toBeUndefined();
            act(() => {
                useRunStore.getState().applyEvent('c1', { type: 'run_stopped', run_id: 'r1', data: {} } as RunEvent, '1-2');
            });
            expect(mockOnRetry).toBeDefined();
        });

        it('is not offered for an error that a retry cannot fix, or for a turn without a question', () => {
            mockTransient = false;
            renderWithRetry(jest.fn()).unmount();
            expect(mockOnRetry).toBeUndefined();
            mockTransient = true;
            renderWithRetry(jest.fn(), { ...failed, question: '' });
            expect(mockOnRetry).toBeUndefined();
        });
    });

    it('asks the server for the final state of a turn stored as running once no run is in progress', async () => {
        mockGetLinsight.mockReturnValue(queued);
        render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        await act(async () => { jest.advanceTimersByTime(0); });
        expect(mockReconcile).toHaveBeenCalledWith('sv1');
        await act(async () => { jest.advanceTimersByTime(2000); });
        expect(mockReconcile).toHaveBeenCalledTimes(2);
    });

    it('waits while the conversation has a run in progress, and leaves an ended turn alone', async () => {
        act(() => {
            useRunStore.getState().applyEvent('c1', { type: 'run_started', run_id: 'r1', data: {} } as RunEvent, '1-1');
        });
        mockGetLinsight.mockReturnValue(queued);
        const first = render(<TaskTurnPanel versionId="sv1" conversationId="c1" />);
        await act(async () => { jest.advanceTimersByTime(20000); });
        expect(mockReconcile).not.toHaveBeenCalled();
        act(() => {
            useRunStore.getState().applyEvent('c1', { type: 'run_finished', run_id: 'r1', data: {} } as RunEvent, '1-2');
        });
        await act(async () => { jest.advanceTimersByTime(0); });
        expect(mockReconcile).toHaveBeenCalledTimes(1);

        first.unmount();
        mockReconcile.mockClear();
        mockGetLinsight.mockReturnValue({ ...failed, taskError: '' });
        render(<TaskTurnPanel versionId="sv2" conversationId="c2" />);
        await act(async () => { jest.advanceTimersByTime(20000); });
        expect(mockReconcile).not.toHaveBeenCalled();
    });
});
