/** @jest-environment node */
import { renderToStaticMarkup } from 'react-dom/server';
import { TaskTurnRetryContext } from '~/components/Chat/runPageContext';
import { TaskTurnPanel } from './TaskTurnPanel';

const mockRetry = jest.fn();
const mockGetLinsight = jest.fn();
let mockOnRetry: (() => void | Promise<void>) | undefined;
let mockShareToken: string | undefined;

jest.mock('~/api/linsight', () => ({ getLinsightSessionVersionList: jest.fn(), getLinsightTaskList: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/hooks/useAutoScroll', () => ({ useAutoScroll: jest.fn() }));
jest.mock('~/hooks/useLinsightManager', () => ({ useLinsightManager: () => ({
    getLinsight: mockGetLinsight,
    switchAndUpdateLinsight: jest.fn(),
    updateLinsight: jest.fn(),
}) }));
jest.mock('~/hooks/useLinsightQueuePolling', () => ({ useLinsightQueuePolling: jest.fn() }));
jest.mock('react-router-dom', () => ({ useParams: () => ({ token: mockShareToken }) }));
jest.mock('~/store/linsight', () => ({ SopStatus: { Running: 'running', Stoped: 'stoped', completed: 'completed' } }));
jest.mock('lucide-react', () => ({ OctagonX: () => null }));
jest.mock('~/components/ChatErrorCard', () => ({
    isTransientErrorType: (type?: string) => ['rate_limit', 'network_timeout', 'service_unavailable'].includes(type ?? ''),
    ChatErrorCard: ({ onRetry }: { onRetry?: () => void | Promise<void> }) => { mockOnRetry = onRetry; return null; },
}));
jest.mock('~/components/Linsight/Artifacts/ResultSection', () => ({ ResultSection: () => null }));
jest.mock('./AnswerFallback', () => ({ AnswerFallback: () => null }));
jest.mock('./BreathingRow', () => ({ BreathingRow: () => null }));
jest.mock('./ExecutionTimeline', () => ({ ExecutionTimeline: () => null }));
jest.mock('./QueueCard', () => ({ QueueCard: () => null }));
jest.mock('./ResultPanel', () => ({ ResultPanel: () => null }));
jest.mock('./TaskStepRow', () => ({ TaskStepRow: () => null }));
jest.mock('./taskTurnLoad', () => ({ useReportTaskTurnLoadFailed: () => jest.fn() }));

const renderPanel = (props: { readOnly?: boolean } = {}) => renderToStaticMarkup(
    <TaskTurnRetryContext.Provider value={mockRetry}>
        <TaskTurnPanel versionId="task-1" {...props} />
    </TaskTurnRetryContext.Provider>,
);

beforeEach(() => {
    jest.clearAllMocks();
    mockOnRetry = undefined;
    mockShareToken = undefined;
    mockRetry.mockResolvedValue(true);
    mockGetLinsight.mockReturnValue({
        status: 'stoped', question: 'Original question', taskError: 'failed',
        taskErrorInfo: { error_type: 'rate_limit' },
        tasks: [], sessionSteps: [], file_list: [], files: [], queueCount: 0,
    });
});

it.each(['rate_limit', 'network_timeout', 'service_unavailable'])('retries a recoverable %s through the send entry of the page', async (errorType) => {
    mockGetLinsight.mockReturnValue({ ...mockGetLinsight(), taskErrorInfo: { error_type: errorType } });
    renderPanel();
    expect(mockOnRetry).toBeDefined();
    await mockOnRetry?.();
    expect(mockRetry).toHaveBeenCalledWith('Original question');
});

it('blocks duplicate clicks while the first retry is pending', async () => {
    let resolve: ((accepted: boolean) => void) | undefined;
    mockRetry.mockImplementation(() => new Promise<boolean>((done) => { resolve = done; }));
    renderPanel();
    const first = mockOnRetry?.();
    await mockOnRetry?.();
    expect(mockRetry).toHaveBeenCalledTimes(1);
    resolve?.(true);
    await first;
});

it.each(['auth_error', 'content_filter', 'quota_exhausted', 'credit_exhausted', 'context_overflow', 'unknown'])('does not offer a blind retry for %s', (errorType) => {
    mockGetLinsight.mockReturnValue({ ...mockGetLinsight(), taskErrorInfo: { error_type: errorType } });
    renderPanel();
    expect(mockOnRetry).toBeUndefined();
});

it('keeps the share/read-only carrier non-interactive', () => {
    renderPanel({ readOnly: true });
    expect(mockOnRetry).toBeUndefined();
    expect(mockRetry).not.toHaveBeenCalled();
});

it('does not offer a retry on a share route without an explicit readOnly prop', () => {
    mockShareToken = 'shared-conversation';
    renderPanel();
    expect(mockOnRetry).toBeUndefined();
    expect(mockRetry).not.toHaveBeenCalled();
});
