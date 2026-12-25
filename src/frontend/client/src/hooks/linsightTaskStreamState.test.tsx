import { act, renderHook } from '@testing-library/react';
import React from 'react';
// Exercise the existing task store; no new shared state is introduced.
// eslint-disable-next-line no-restricted-imports
import { RecoilRoot } from 'recoil';
import { getLinsightSessionVersionList, getLinsightTaskList } from '~/api/linsight';
import { SopStatus, type LinsightInfo } from '~/store/linsight';
import { useLinsightManager } from './useLinsightManager';
import { useLinsightWebSocket } from './Websocket';

jest.mock('sse.js', () => ({ SSE: class {} }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: jest.fn() }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/api/request', () => ({ ...jest.requireActual('~/api/request'), managementStreamUrl: (url: string) => url }));
jest.mock('~/hooks/inviteQuotaRefresh', () => ({ refreshInviteQuota: jest.fn() }));
jest.mock('~/api/linsight', () => ({
    getLinsightSessionVersionList: jest.fn(), getLinsightTaskList: jest.fn(),
    userInputLinsightEvent: jest.fn(), userStopLinsightEvent: jest.fn(),
}));

class SocketDouble {
    static OPEN = 1;
    static instances: SocketDouble[] = [];
    readyState = 0;
    onopen?: () => void;
    onmessage?: (event: { data: string }) => void;
    onclose?: () => void;
    constructor() { SocketDouble.instances.push(this); }
    open() { this.readyState = 1; this.onopen?.(); }
    close() { this.readyState = 3; }
    message(event_type: string, data: object) { this.onmessage?.({ data: JSON.stringify({ event_type, data }) }); }
}
const originalSocket = globalThis.WebSocket;
const wrapper = ({ children }: { children: React.ReactNode }) => <RecoilRoot>{children}</RecoilRoot>;
const failedVersion = {
    id: 'task-1', status: 'failed',
    output_result: { error_message: 'Previous model failed', error_type: 'service_unavailable' },
};
/** Clears the previous failure and puts the version back in progress. */
const running = { status: SopStatus.Running, taskError: '', taskErrorInfo: undefined };
function mount() {
    const hook = renderHook(() => {
        const manager = useLinsightManager();
        useLinsightWebSocket('task-1');
        return manager;
    }, { wrapper });
    act(() => hook.result.current.createLinsight('task-1', {
        session_id: 'chat-1', question: 'Original question', status: SopStatus.Stoped,
        taskError: 'Previous model failed', taskErrorInfo: { error_type: 'service_unavailable' },
        output_result: failedVersion.output_result, execute_feedback: 'Old feedback', queueCount: 3,
        tasks: [], sessionSteps: [], file_list: [],
    } as unknown as Omit<LinsightInfo, 'id'>));
    return hook;
}
beforeEach(() => {
    jest.clearAllMocks();
    SocketDouble.instances = [];
    globalThis.WebSocket = SocketDouble as unknown as typeof WebSocket;
    (getLinsightSessionVersionList as jest.Mock).mockResolvedValue([{ id: 'task-1', status: 'in_progress' }]);
    (getLinsightTaskList as jest.Mock).mockResolvedValue([]);
});
afterEach(() => { globalThis.WebSocket = originalSocket; });

it('opens the task stream once the version runs and receives clarification without a refresh', async () => {
    const { result } = mount();
    expect(SocketDouble.instances).toHaveLength(0);
    act(() => result.current.updateLinsight('task-1', running));
    expect(SocketDouble.instances).toHaveLength(1);
    await act(async () => SocketDouble.instances[0].open());
    act(() => SocketDouble.instances[0].message('user_input', { task_id: 'task-1', params: ['Please confirm'] }));
    const info = result.current.getLinsight('task-1')!;
    expect(info.status).toBe(SopStatus.Running);
    expect(info.sessionSteps).toEqual([expect.objectContaining({ step_type: 'call_user_input', params: ['Please confirm'] })]);
});

it('ignores a retired socket error while still displaying errors from the current one', async () => {
    jest.spyOn(console, 'error').mockImplementation(() => undefined);
    const { result } = mount();
    act(() => result.current.updateLinsight('task-1', running));
    const oldSocket = SocketDouble.instances[0];
    await act(async () => oldSocket.open());
    act(() => oldSocket.message('error_message', { error: 'First run failed', error_type: 'network_timeout' }));
    expect(result.current.getLinsight('task-1')!.taskError).toBe('First run failed');
    act(() => result.current.updateLinsight('task-1', running));
    act(() => oldSocket.message('error_message', { error: 'Late first failure' }));
    expect(result.current.getLinsight('task-1')!.status).toBe(SopStatus.Running);
    expect(result.current.getLinsight('task-1')!.taskError).toBe('');
    act(() => SocketDouble.instances[1].message('error_message', { error: 'Current run failed', error_type: 'rate_limit' }));
    expect(result.current.getLinsight('task-1')!.status).toBe(SopStatus.Stoped);
    expect(result.current.getLinsight('task-1')!.taskErrorInfo?.error_type).toBe('rate_limit');
});

it('recovers a run that completed before its socket opened', async () => {
    (getLinsightSessionVersionList as jest.Mock).mockResolvedValue([{
        id: 'task-1', status: 'completed', output_result: { answer: 'Replacement model answered', final_files: [] },
    }]);
    const { result } = mount();
    act(() => result.current.updateLinsight('task-1', running));
    await act(async () => SocketDouble.instances[0].open());
    expect(result.current.getLinsight('task-1')!.status).toBe(SopStatus.completed);
    expect(result.current.getLinsight('task-1')!.output_result.answer).toBe('Replacement model answered');
    expect(result.current.getLinsight('task-1')!.taskError).toBe('');
});
