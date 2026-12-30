import React, { useCallback as mockUseCallback, useState as mockUseState } from 'react';
import { Toaster } from '@bisheng/ui';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import ChatView from './ChatView';
import { parkChatAsk } from './chatAskHandoff';
import type { DefaultModelState } from '~/api/dsh';

const mockLanding = jest.fn();
const mockSend = jest.fn<Promise<boolean>, [string]>();
const mockRegenerate = jest.fn();
const mockNoop = () => undefined;
const mockConfig = { models: [{ id: '1', name: 'Alpha', displayName: 'Alpha' }] };
let mockDefault: DefaultModelState | undefined;
let mockComposer: { modelOptions?: { id: string }[]; defaultModelNotice?: boolean; disabled: boolean; onSend: (text: string) => Promise<boolean> };
let mockConfigReady = false;
let mockConfigError: Error | undefined;
let mockWorkbench: { data: { models?: { id: string }[] }; isError: boolean };
let mockStreaming = false;
let mockHistoryLoading = false;
let mockKnowledgeAccessVerifying = false;
const mockDeactivationCallbacks = new Set<() => void>();
const mockLinsightMap = new Map();
let mockHostHeader = false;
const mockPinFirstTurn = jest.fn();
const mockDraftKeys: (string | undefined)[] = [];
let mockTurnCreated: ((id: string) => void) | undefined;

jest.mock('~/hooks/useClientEnvironment', () => ({
  useClientEnvironment: () => ({ channel: 'web', capabilities: { hasHostChatHeader: mockHostHeader } }),
  useClientLayout: () => ({ identity: { capabilities: { hasHostChatHeader: mockHostHeader } }, prefersMobileLayout: true }),
}));

jest.mock('~/components/ApiRequestFailure', () => ({ ApiRequestFailure: () => null }));
jest.mock('./attachments/collectChatAttachments', () => ({ collectChatAttachments: () => [] }));
jest.mock('react-activation', () => ({
  useActivate: () => undefined,
  useUnactivate: (callback: () => void) => {
    jest.requireActual('react').useEffect(() => {
      mockDeactivationCallbacks.add(callback);
      return () => mockDeactivationCallbacks.delete(callback);
    }, [callback]);
  },
}));
jest.mock('recoil', () => ({
  useRecoilState: (key: string) => jest.requireActual('react').useState(
    key === 'task' ? false : key === 'model' ? { id: 1, name: 'Alpha' } : '',
  ),
}));
jest.mock('~/store', () => ({ __esModule: true, default: { chatModel: 'model', selectedAgentTools: 'tools' } }));
jest.mock('~/store/linsight', () => ({
  taskModeState: 'task',
  taskModeSkillsState: () => 'skills',
  SopStatus: { NotStarted: 'not_started', SopGenerating: 'generating', SopGenerated: 'generated', Running: 'running' },
}));
jest.mock('@tanstack/react-query', () => ({ useQuery: () => ({ data: null }) }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'tester', plugins: [] } }) }));
jest.mock('~/hooks/queries/data-provider', () => ({
  useGetBsConfig: () => ({ data: mockConfigReady ? mockConfig : undefined, isSuccess: mockConfigReady && !mockConfigError, error: mockConfigError }),
  useGetOrgToolList: () => ({ data: [], isSuccess: false }),
}));
jest.mock('~/hooks/queries/queries', () => ({ useGetWorkbenchModelsQuery: () => mockWorkbench }));
jest.mock('~/hooks/useLocalize', () => ({ __esModule: true, default: () => (key: string) => key }));
jest.mock('~/hooks/usePrefersMobileLayout', () => ({ __esModule: true, default: () => true }));
jest.mock('~/hooks/useMediaQuery', () => ({ __esModule: true, default: () => true }));
jest.mock('~/hooks/useSessionPresence', () => ({ useSessionPresence: () => ({ ensureLeaseId: mockNoop }) }));
jest.mock('~/hooks/useChatModelResolution', () => ({
  readAdminDefaultModelId: () => undefined, moveConversationModel: () => undefined,
  pinFirstTurnModel: (...args: unknown[]) => mockPinFirstTurn(...args),
  useChatModelResolution: ({ draftIdentity }: { draftIdentity?: string }) => {
    mockDraftKeys.push(draftIdentity);
    return { persistPick: mockNoop };
  },
}));
jest.mock('~/api/dsh', () => ({}));
jest.mock('~/hooks/useDefaultModel', () => ({
  ...jest.requireActual('~/hooks/useDefaultModel'),
  useDefaultModel: () => ({ state: mockDefault, settled: true, saving: false, save: jest.fn() }),
}));
jest.mock('~/hooks/useMessageSelection', () => ({
  useExitSelectionOnChatChange: () => undefined,
  useMessageSelection: () => ({ state: { active: false }, getSelectedIds: mockNoop, exitSelectionMode: mockNoop }),
}));
jest.mock('~/hooks/useLinsightManager', () => ({
  useLinsightManager: () => ({ getLinsight: mockNoop, updateLinsight: mockNoop, linsightMap: mockLinsightMap }),
}));
jest.mock('~/hooks/useAiChat', () => ({
  __esModule: true,
  default: (conversationId: string) => {
    const [selectedOrgKbs, setSelectedOrgKbs] = mockUseState<{ id: string; name: string; type: string }[]>([]);
    const [messages, setMessages] = mockUseState<{ text: string; messageId: string }[]>([]);
    const sendMessage = mockUseCallback(async (text: string, _files?: unknown, opts?: { onTurnCreated?: (id: string) => void }) => {
      mockTurnCreated = opts?.onTurnCreated;
      const accepted = await mockSend(text);
      if (accepted) setMessages([{ text, messageId: 'question' }]);
      return accepted;
    }, []);
    return { selectedOrgKbs, setSelectedOrgKbs, messages, sendMessage, regenerate: mockRegenerate,
      knowledgeAccessVerifying: mockKnowledgeAccessVerifying,
      conversationId, isStreaming: mockStreaming,
      isLoading: mockHistoryLoading, stopGenerating: mockNoop };
  },
}));
jest.mock('~/components/Chat/TaskInviteQuota', () => ({
  useTaskInviteQuota: () => ({ bar: null, dialog: null, allowSend: () => true }),
}));
jest.mock('~/components/Chat/Messages/Content/useCitationReferencePanel', () => ({
  useCitationReferencePanel: () => ({ citationPanelElement: null, closeCitationPanel: mockNoop }),
}));
jest.mock('~/components/Linsight/Artifacts/useWorkspacePanel', () => ({
  useWorkspacePanel: () => ({ open: false, fullscreen: false, comparing: false,
    closeWorkspace: mockNoop, setFullscreen: mockNoop }),
}));
jest.mock('~/components/Linsight/Artifacts/useCompareTransitionFreeze', () => ({
  useCompareTransitionFreeze: () => ({ rowRef: null, chatRef: null }),
}));
jest.mock('~/components/Linsight/Artifacts/artifactUtils', () => ({
  collectConversationWorkspaceFiles: () => [], getWorkspaceLoadState: () => 'ready',
}));
jest.mock('~/components/Linsight/Execution/taskTurnLoad', () => ({
  TaskTurnLoadContext: jest.requireActual('react').createContext(null),
}));
jest.mock('~/components/Linsight/Execution/stepUtils', () => ({}));
jest.mock('~/components/Linsight/Execution/PinnedTaskPanel', () => ({ PinnedTaskPanel: () => null }));
jest.mock('./PendingSteerMessages', () => ({ PendingSteerMessages: () => null }));
jest.mock('~/components/Linsight/Execution/ClarifyCard', () => ({ RunClarifyCard: () => null }));
jest.mock('~/components/Linsight/Artifacts/WorkspacePanel', () => ({ WorkspacePanel: () => null }));
jest.mock('~/api/linsight', () => ({}));
jest.mock('~/api/messageExport', () => ({}));
jest.mock('~/api/request', () => ({ showApiError: () => undefined }));
jest.mock('~/types/chat', () => ({ QueryKeys: {} }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockNoop }) }));
jest.mock('~/common', () => ({ NotificationSeverity: { WARNING: 'warning' } }));
jest.mock('~/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }));
jest.mock('./Landing', () => ({ __esModule: true, default: () => { mockLanding(); return <div>Welcome</div>; } }));
jest.mock('~/components/Conversations/SearchHistory', () => ({ SearchHistory: () => null }));
jest.mock('./DailyFeaturedApps', () => ({ DailyFeaturedApps: () => <div>Featured apps</div> }));
jest.mock('./Presentation', () => ({ __esModule: true, default: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
jest.mock('~/components/Chat/AiChatInput', () => ({
  __esModule: true,
  default: (props: typeof mockComposer & { elevated?: boolean; value: string; onChange: (value: string) => void }) => {
    mockComposer = props;
    return <>
      <input aria-label={props.elevated ? 'Landing composer' : 'Conversation composer'} value={props.value} onChange={event => props.onChange(event.target.value)} />
      <button onClick={() => props.onSend(props.value)}>Send</button>
    </>;
  },
}));
jest.mock('~/components/Chat/AiChatMessages', () => ({
  __esModule: true,
  default: ({ messages, onRegenerate }: { messages: { text: string }[]; onRegenerate: (id: string) => void }) => <>
    <div>{messages.map(message => message.text).join('\n')}</div>
    <button onClick={() => onRegenerate('question')}>Retry answer</button>
  </>,
}));
jest.mock('~/components/Chat/MessageSelection', () => ({ ExportFormatSheet: () => null, MessageSelectionToolbar: () => null }));
jest.mock('~/pages/Subscription/Article/AddToKnowledgeModal', () => ({ AddToKnowledgeModal: () => null }));

function View({ revision = 0 }: { revision?: number }) {
  return <MemoryRouter initialEntries={['/c/new']}><Routes><Route path="/c/:conversationId" element={<ChatView index={revision} />} /></Routes></MemoryRouter>;
}
function open() {
  return render(<View />);
}
beforeEach(() => {
  localStorage.clear();
  mockDefault = undefined;
  mockConfigReady = false;
  mockConfigError = undefined;
  mockWorkbench = { data: {}, isError: false };
  mockStreaming = false;
  mockHistoryLoading = false;
  mockKnowledgeAccessVerifying = false;
  mockHostHeader = false;
  mockPinFirstTurn.mockReset();
  mockDraftKeys.length = 0;
  mockTurnCreated = undefined;
});

test('the mobile host waits for model config before accepting the first draft', async () => {
  mockHostHeader = true;
  mockSend.mockResolvedValue(true);
  const notices: Record<string, unknown>[] = [];
  const host = window as Window & {
    BishengMobile?: { postMessage: (message: string) => void };
    __bsMobileHost?: { send: (draft: unknown) => Promise<void> };
  };
  host.BishengMobile = { postMessage: message => notices.push(JSON.parse(message)) };
  const view = open();
  try {
    expect(notices).toEqual([]);
    const api = host.__bsMobileHost!;
    await act(async () => { await api.send({ text: 'Describe this image', modelId: 1 }); });
    expect(mockSend).not.toHaveBeenCalled();
    expect(notices).toEqual([{ type: 'send-failed', handedOff: false }]);

    mockConfigReady = true;
    view.rerender(<View revision={1} />);
    expect(notices.slice(1)).toEqual([{ type: 'shell-ready' }, { type: 'blank-ready' }]);
    await act(async () => { await api.send({ text: 'Describe this image', modelId: 1 }); });
    expect(mockSend).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Describe this image')).toBeInTheDocument();
  } finally {
    delete host.BishengMobile;
  }
});

test('checking restored permissions does not show a loading toast', () => {
  mockKnowledgeAccessVerifying = true;
  render(<><View /><Toaster /></>);
  expect(document.querySelector('[data-bisheng-notice] [role="status"]')).toBeEmptyDOMElement();
  expect(screen.queryByText('knowledgeAccess.checking')).not.toBeInTheDocument();
});

test('ordinary new chats still show the welcome page', () => {
  mockConfigReady = true;
  open();
  expect(screen.getByText('Welcome')).toBeInTheDocument();
  expect(screen.getByText('Featured apps')).toBeInTheDocument();
  expect(screen.getByRole('textbox', { name: 'Landing composer' })).toBeInTheDocument();
});

test('opening a conversation delays the skeleton and removes it as soon as history resolves', () => {
  jest.useFakeTimers();
  try {
    mockHistoryLoading = true;
    const view = (index: number) => <MemoryRouter><ChatView id="existing" index={index} /></MemoryRouter>;
    const { container, rerender } = render(view(0));
    act(() => jest.advanceTimersByTime(299));
    expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
    act(() => jest.advanceTimersByTime(1));
    expect(screen.getByRole('status')).toHaveTextContent('dshChat.loadingConversation');
    expect(container.querySelector('.dsh-chat-content [data-slot="skeleton"]')).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).toBeNull();
    mockHistoryLoading = false;
    rerender(view(1));
    expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'Conversation composer' })).toBeInTheDocument();
  } finally {
    jest.useRealTimers();
  }
});

const hiddenCompany: DefaultModelState = {
  personal: { mode: null, model_id: null, unavailable: false },
  tenant: { model_id: 1, visible: false },
  effective: { source: 'last', model_id: null },
};

test('losing the only cached model removes it from the picker and keeps the unsent draft', async () => {
  mockConfigReady = true;
  const view = open();
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep this draft' } });
  expect(mockComposer.modelOptions).toEqual(mockConfig.models);
  mockDefault = hiddenCompany;
  view.rerender(<View revision={1} />);
  expect(mockComposer.modelOptions).toEqual([]);
  expect(mockComposer.disabled).toBe(true);
  expect(screen.getByText('dshChat.noModelsConfigured')).toBeInTheDocument();
  await act(async () => { expect(await mockComposer.onSend('Keep this draft')).toBe(false); });
  expect(mockSend).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox')).toHaveValue('Keep this draft');
  mockDefault = {
    ...hiddenCompany,
    tenant: { model_id: 1, visible: true },
    effective: { source: 'tenant', model_id: 1 },
  };
  view.rerender(<View revision={2} />);
  expect(mockComposer.disabled).toBe(false);
  expect(mockComposer.modelOptions).toEqual(mockConfig.models);
});

test('retrying a message also checks availability, including after access is restored', async () => {
  mockConfigReady = true;
  mockSend.mockResolvedValue(true);
  const view = open();
  await act(async () => { await mockComposer.onSend('A question'); });
  const retry = () => fireEvent.click(screen.getByRole('button', { name: 'Retry answer' }));
  mockDefault = hiddenCompany;
  view.rerender(<View revision={1} />);
  expect(mockComposer.disabled).toBe(true);
  retry();
  expect(mockRegenerate).not.toHaveBeenCalled();
  mockDefault = { ...hiddenCompany, tenant: { model_id: 1, visible: true }, effective: { source: 'tenant', model_id: 1 } };
  view.rerender(<View revision={2} />);
  retry();
  expect(mockRegenerate).toHaveBeenCalledWith('question');
});

test('a handoff cannot reselect a hidden model from the stale config', () => {
  mockConfigReady = true;
  mockDefault = hiddenCompany;
  parkChatAsk({ text: 'Do not send', modelId: 1 });
  open();
  expect(screen.getByRole('textbox', { name: 'Landing composer' })).toHaveValue('Do not send');
  expect(mockSend).not.toHaveBeenCalled();
});

test('a failed workbench refresh cannot re-enable an excluded model for a knowledge handoff', () => {
  mockConfigReady = true;
  mockConfigError = new Error('catalog refresh failed');
  mockWorkbench = { data: { models: [] }, isError: true };
  parkChatAsk({ text: 'Keep this question', modelId: 1, space: { id: '11', name: 'Space' } });
  open();
  expect(mockComposer.modelOptions).toEqual([]);
  expect(screen.getByRole('textbox')).toHaveValue('Keep this question');
  expect(mockSend).not.toHaveBeenCalled();
});

test('a mobile space ask never mounts the welcome page while config and send become ready', async () => {
  let accept: (accepted: boolean) => void = () => undefined;
  mockSend.mockImplementation(() => new Promise(resolve => { accept = resolve; }));
  parkChatAsk({ text: 'Question from space', modelId: 1, space: { id: '11', name: 'Space' } });
  const view = open();
  expect(mockLanding).not.toHaveBeenCalled();
  expect(screen.getByRole('textbox', { name: 'Conversation composer' })).toBeInTheDocument();
  expect(mockSend).not.toHaveBeenCalled();
  mockConfigReady = true;
  view.rerender(<View revision={1} />);
  expect(mockSend).toHaveBeenCalledTimes(1);
  expect(mockLanding).not.toHaveBeenCalled();
  expect(screen.queryByText('Featured apps')).not.toBeInTheDocument();
  await act(async () => { accept(true); });
  expect(screen.getByText('Question from space')).toBeInTheDocument();
  expect(mockLanding).not.toHaveBeenCalled();
});

test('an unavailable model returns to the editable welcome composer', () => {
  mockConfigReady = true;
  parkChatAsk({ text: 'Keep my question', modelId: 99, space: { id: '11', name: 'Space' } });
  open();
  expect(screen.getByRole('textbox', { name: 'Landing composer' })).toHaveValue('Keep my question');
  expect(mockSend).not.toHaveBeenCalled();
});


function PersistentView({ onNavigate }: { onNavigate: (navigate: ReturnType<typeof useNavigate>) => void }) {
  onNavigate(useNavigate());
  // Like the KeepAlive shell, keep the chat mounted while location is settings.
  return <ChatView id="new" />;
}

test('the upgrade notice only mounts on the active new chat, never over settings', () => {
  mockConfigReady = true;
  let navigate: ReturnType<typeof useNavigate> = () => undefined;
  render(<MemoryRouter initialEntries={['/c/new']}>
    <PersistentView onNavigate={value => { navigate = value; }} />
  </MemoryRouter>);
  expect(mockComposer.defaultModelNotice).toBe(true);
  act(() => navigate('/settings/account'));
  expect(mockComposer.defaultModelNotice).toBe(false);
  act(() => navigate('/c/new'));
  expect(mockComposer.defaultModelNotice).toBe(true);
  act(() => mockDeactivationCallbacks.forEach(callback => callback()));
  expect(mockComposer.defaultModelNotice).toBe(false);
});

test('a cached unsent project draft survives settings and resets on an explicit new intent', () => {
  let navigate: ReturnType<typeof useNavigate> = () => undefined;
  const projectPath = '/c/new?projectId=11111111-1111-4111-8111-111111111111';
  render(<MemoryRouter initialEntries={[{ pathname: '/c/new', search: projectPath.slice('/c/new'.length), state: { newChatKey: 'draft-a' } }]}>
    <PersistentView onNavigate={value => { navigate = value; }} />
  </MemoryRouter>);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Unsent project question' } });
  act(() => navigate('/settings/account?dshSettings=1'));
  expect(screen.getByRole('textbox')).toHaveValue('Unsent project question');
  act(() => navigate(projectPath, { state: { newChatKey: 'draft-a' } }));
  expect(screen.getByRole('textbox')).toHaveValue('Unsent project question');
  act(() => navigate(projectPath, { state: { newChatKey: 'draft-b' } }));
  expect(screen.getByRole('textbox')).toHaveValue('');
});

test('an old pending send does not clear the next project draft text', async () => {
  let finish: (accepted: boolean) => void = () => undefined;
  mockSend.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  mockConfigReady = true;
  let navigate: ReturnType<typeof useNavigate> = () => undefined;
  render(<MemoryRouter initialEntries={[{ pathname: '/c/new', state: { newChatKey: 'draft-a' } }]}>
    <PersistentView onNavigate={value => { navigate = value; }} />
  </MemoryRouter>);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Question A' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  expect(mockSend).toHaveBeenCalledWith('Question A');
  act(() => navigate('/c/new', { state: { newChatKey: 'draft-b' } }));
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Question B' } });
  await act(async () => { finish(true); });
  expect(screen.getByRole('textbox')).toHaveValue('Question B');
});

// Default model feature (Codex review, minimal plan P1-1): a new conversation keeps the
// model its first turn was sent with (a default leaves no record under `new`).
test('a new conversation records the model of its first turn, even after leaving the draft', async () => {
  mockSend.mockReset().mockResolvedValue(true);
  mockConfigReady = true;
  let navigate: ReturnType<typeof useNavigate> = () => undefined;
  render(<MemoryRouter initialEntries={[{ pathname: '/c/new', state: { newChatKey: 'draft-a' } }]}>
    <PersistentView onNavigate={value => { navigate = value; }} />
  </MemoryRouter>);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'First' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  await act(async () => undefined);
  expect(mockSend).toHaveBeenCalledWith('First');
  // The page moves on to another draft before the server assigns the conversation id.
  act(() => navigate('/c/new', { state: { newChatKey: 'draft-b' } }));
  act(() => mockTurnCreated?.('real-1'));
  expect(mockPinFirstTurn).toHaveBeenCalledWith('tester', 'draft-a', 'real-1', 1);
});

// Codex review (minimal plan, third pass, P1-1): a directly opened page has no draft key
// ("default" for every such page); each one gets its own, so an abandoned draft's pick is
// never inherited, and it stays the same while the page lives.
test('directly opened new chats in one tab never share a draft model record', () => {
  mockConfigReady = true;
  const first = open();
  const firstKey = mockDraftKeys[mockDraftKeys.length - 1];
  first.rerender(<View revision={1} />);
  expect(mockDraftKeys[mockDraftKeys.length - 1]).toBe(firstKey);
  first.unmount(); // the draft is abandoned
  open();
  const secondKey = mockDraftKeys[mockDraftKeys.length - 1];
  expect(firstKey).not.toBe('default');
  expect(secondKey).not.toBe('default');
  expect(secondKey).not.toBe(firstKey);
});
