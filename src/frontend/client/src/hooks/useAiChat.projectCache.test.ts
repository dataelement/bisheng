import { act, renderHook, waitFor } from '@testing-library/react';
import useAiChat from './useAiChat';

const mockQueryClient = new (jest.requireActual('@tanstack/react-query').QueryClient)({
  defaultOptions: { queries: { retry: false, cacheTime: Infinity } },
});
let mockProjectAccount = { id: 'test-user', tenant_id: 1 };
const mockAddConversation = jest.fn((data: unknown) => data);
const mockReportProjectCreated = jest.fn();
let mockDesktop = false;
let mockSendRunMessage: jest.Mock;
let mockGenTitle: jest.Mock;
let mockShowToast: jest.Mock;

jest.mock('react-activation', () => ({ useActivate: jest.fn() }));
jest.mock('~/utils/clientEnvironment', () => {
  const actual = jest.requireActual('~/utils/clientEnvironment');
  const snapshots = new Map();
  return { ...actual,
    getClientEnvironment: () => {
      const base = actual.getClientEnvironment();
      const channel = mockDesktop ? 'desktop' : 'web';
      if (snapshots.get(channel)?.base !== base) snapshots.set(channel, { base, value: { ...base, channel } });
      return snapshots.get(channel).value;
    },
    readDesktopPresentation: () => ({ reportProjectConversationCreated: mockReportProjectCreated }),
  };
});
jest.mock('./useRunEvents', () => ({ useRunEvents: () => ({ follow: jest.fn() }) }));
jest.mock('~/api/runApi', () => ({
  sendRunMessage: (...args: unknown[]) => mockSendRunMessage(...args),
  stopConversationRun: jest.fn().mockResolvedValue(undefined),
  rewindConversationMessage: jest.fn().mockResolvedValue(undefined),
}));
jest.mock('~/api/chatApi', () => ({ getAgentMessages: jest.fn().mockResolvedValue([]), getSessionName: jest.fn().mockResolvedValue('') }));
jest.mock('~/api/memory', () => ({ getMemoryFlagsApi: () => Promise.resolve({}), mergeMemoryFlags: (messages: unknown) => messages }));
jest.mock('~/api/request', () => ({ __esModule: true, default: {}, translateApiErrorMessage: () => 'failed' }));
jest.mock('recoil', () => ({ useRecoilState: (atom: { __testValue?: unknown }) => [atom?.__testValue, jest.fn()] }));
jest.mock('~/store', () => ({ __esModule: true, default: {
  chatModel: { __testValue: { id: 1, name: 'test-model' } }, selectedAgentTools: { __testValue: [] },
} }));
jest.mock('~/store/linsight', () => ({ taskModeSkillsState: () => ({ __testValue: [] }) }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: mockProjectAccount, isAuthenticated: true }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockShowToast }) }));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetBsConfig: () => ({ data: { models: [{ id: 1, visual: true }] } }) }));
jest.mock('~/hooks/useKnowledgeSpaceAccess', () => ({
  useKnowledgeSpaceAccess: (selection: unknown[]) => ({ available: selection, blocked: false, message: '' }),
}));
jest.mock('~/utils/mediaAttachmentUtils', () => ({ isMediaAttachmentFile: () => false }));
jest.mock('~/hooks/useLinsightManager', () => ({
  useLinsightManager: () => ({ createLinsight: jest.fn(), updateLinsight: jest.fn(), linsightMap: new Map() }),
}));
jest.mock('~/api/linsight', () => ({ startLinsight: jest.fn().mockResolvedValue(undefined), getLinsightSessionVersionList: jest.fn().mockResolvedValue([]) }));
jest.mock('~/types/chat', () => ({
  QueryKeys: { allConversations: 'allConversations' },
  dataService: { genTitle: (...args: unknown[]) => mockGenTitle(...args) },
}));
jest.mock('~/utils', () => ({
  addConversation: (...args: [unknown]) => mockAddConversation(...args), updateConvoFields: (data: unknown) => data,
}));
jest.mock('@tanstack/react-query', () => ({
  ...jest.requireActual('@tanstack/react-query'),
  useQueryClient: () => mockQueryClient,
}));

const renderChat = (conversationId: string) => renderHook(({ cid }) => useAiChat(cid), { initialProps: { cid: conversationId } });
beforeEach(() => {
  mockQueryClient.clear();
  mockProjectAccount = { id: 'test-user', tenant_id: 1 };
  mockDesktop = false;
  mockAddConversation.mockClear();
  mockReportProjectCreated.mockClear();
  mockShowToast = jest.fn();
  mockSendRunMessage = jest.fn();
  mockGenTitle = jest.fn().mockResolvedValue({});
  localStorage.clear();
});

describe('project sidebar during creation', () => {
  const projectId = '11111111-1111-4111-8111-111111111111';
  const identity = `${window.location.origin}:1:test-user`;
  const snapshotKey = ['chat-projects', identity];
  const listKey = ['chat-projects-conversations', identity, projectId, ''];
  const seed = () => {
    window.history.replaceState({}, '', `/workspace/c/new?projectId=${projectId}`);
    mockQueryClient.setQueryData(snapshotKey, { identity: { tenant_id: 1, user_id: 1 },
      projects: [{ id: projectId, name: 'Project' }], memberships: [] });
    mockQueryClient.setQueryData(listKey, { pages: [{ data: [], total: 0, next_cursor: null }], pageParams: [undefined] });
    mockQueryClient.setQueryData(['allConversations'], { pages: [{ conversations: [] }], pageParams: [undefined] });
  };
  const accept = (conversationId: string, runId = 'r1') => ({
    status_code: 200, status_message: 'SUCCESS',
    data: { run_id: runId, disposition: 'started', message_id: 'm1', conversation_id: conversationId },
  });

  it.each([false, true])('publishes the created conversation before any answer finishes, desktop=%s', async desktop => {
    mockDesktop = desktop;
    seed();
    mockSendRunMessage = jest.fn().mockResolvedValue(accept('project-chat'));
    const { result } = renderChat('new');
    await act(async () => { await result.current.sendMessage('Project question'); });
    expect(mockSendRunMessage.mock.calls[0][0]).toMatchObject({ project_id: projectId });
    expect(mockQueryClient.getQueryData(snapshotKey).memberships).toEqual([{ chat_id: 'project-chat', project_id: projectId }]);
    expect(mockQueryClient.getQueryData(listKey).pages[0].data).toEqual([expect.objectContaining({ conversationId: 'project-chat', title: 'com_ui_new_chat' })]);
    expect(mockQueryClient.getQueryData(['allConversations']).pages[0].conversations).toEqual([]);
    expect(mockAddConversation).not.toHaveBeenCalled();
    expect(mockReportProjectCreated.mock.calls).toEqual(desktop ? [[{ conversationId: 'project-chat', projectId }]] : []);
  });

  it('keeps the generated title in the project after the answer finishes', async () => {
    seed();
    mockSendRunMessage = jest.fn().mockResolvedValue(accept('project-chat'));
    mockGenTitle = jest.fn().mockResolvedValue({ title: 'Project answer' });
    const { result } = renderChat('new');
    await act(async () => { await result.current.sendMessage('Project question'); });
    await waitFor(() => expect(mockQueryClient.getQueryData(listKey).pages[0].data[0].title).toBe('Project answer'));
  });

  it('ignores late project writes after switching account', async () => {
    seed();
    let resolveSend!: (value: unknown) => void;
    mockSendRunMessage = jest.fn().mockImplementation(() => new Promise(done => { resolveSend = done; }));
    const { result, rerender } = renderChat('new');
    let pending!: Promise<boolean>;
    await act(async () => { pending = result.current.sendMessage('Project question'); });
    mockProjectAccount = { id: 'other-user', tenant_id: 2 };
    rerender({ cid: 'new' });
    await act(async () => { resolveSend(accept('late-chat')); await pending; });
    expect(mockQueryClient.getQueryData(snapshotKey).memberships).toEqual([]);
    expect(mockQueryClient.getQueryData(listKey).pages[0].data).toEqual([]);
  });

  it('keeps ordinary creation in the ordinary list', async () => {
    window.history.replaceState({}, '', '/workspace/c/new');
    mockQueryClient.setQueryData(['allConversations'], { pages: [{ conversations: [] }], pageParams: [undefined] });
    mockSendRunMessage = jest.fn().mockResolvedValue(accept('ordinary-chat'));
    const { result } = renderChat('new');
    await act(async () => { await result.current.sendMessage('Ordinary question'); });
    expect(mockAddConversation).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ conversationId: 'ordinary-chat' }));
    expect(mockQueryClient.getQueriesData({ queryKey: ['chat-projects-conversations'] })).toEqual([]);
  });
});
