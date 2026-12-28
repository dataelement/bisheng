import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
// eslint-disable-next-line no-restricted-imports -- Verify cleanup of the existing conversation stores.
import { RecoilRoot, useRecoilValue } from 'recoil';
import { normalizeApiError } from '@bisheng/api-client';
import type { Chat } from '~/@types/chat';
import { getChatHistoryApi } from '~/api/apps';
import { showApiError } from '~/api/request';
import AppChat from './index';
import { appConversationsState } from './store/appSidebarAtoms';
import { chatIdState, chatsState, runningState } from './store/atoms';
import { closeAppChatWebSocket } from './useWebsocket';

const mockToast = jest.fn();
jest.mock('~/api/apps', () => ({
  getChatHistoryApi: jest.fn(),
  getFlowApi: async () => ({ data: { id: 'app', flow_type: 10 } }),
  getAssistantDetailApi: async () => ({ data: { id: 'app', flow_type: 5 } }),
}));
jest.mock('~/api/permission', () => ({ checkResourceAction: async () => ({ allowed: true }) }));
jest.mock('~/api/request', () => ({ showApiError: jest.fn() }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockToast }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/store', () => ({ __esModule: true, default: jest.requireActual('~/store/misc').default }));
jest.mock('./ChatView', () => ({ __esModule: true, default: () => <div data-testid="chat-ready" /> }));
jest.mock('./useWebsocket', () => ({ closeAppChatWebSocket: jest.fn() }));

const deletedError = normalizeApiError({ status_code: 13013 }, { message: 'Conversation unavailable' });
function Probe() {
  const location = useLocation();
  const navigate = useNavigate();
  const chatId = useRecoilValue(chatIdState);
  const chats = useRecoilValue(chatsState);
  const running = useRecoilValue(runningState);
  const conversations = useRecoilValue(appConversationsState);
  return <>
    <output data-testid="state">{JSON.stringify({ path: location.pathname + location.search, state: location.state,
      chatId, chats: Object.keys(chats), running: Object.keys(running), conversations: conversations.map(row => row.id) })}</output>
    <button onClick={() => navigate('/app/other/app/5')}>Switch conversation</button>
  </>;
}
function setup({ cached = false, type = 5, shared = false } = {}) {
  const chat: Chat = { flow: { id: 'app', flow_type: type, name: 'App', description: '', logo: '', status: 2,
    create_time: '', update_time: '', user_id: null, guide_word: null, data: { edges: [], nodes: [], viewport: {} } },
  messages: [], historyEnd: false };
  return render(<RecoilRoot initializeState={({ set }) => {
    set(chatIdState, 'deleted');
    const chats: Record<string, Chat> = { other: chat };
    if (cached) chats.deleted = chat;
    set(chatsState, chats);
    set(runningState, { deleted: { running: true }, other: { running: false } } as never);
    set(appConversationsState, ['deleted', 'other'].map(id => ({ id, title: id, flowId: 'app', flowType: type, createdAt: '', updatedAt: '' })));
  }}><MemoryRouter initialEntries={[{ pathname: `/app/deleted/app/${type}`, search: '?origin=apps', state: { appSurfaceReturn: '/apps' } }]}>
    <Probe /><Routes>
      <Route path="/app/:conversationId/:fid/:type" element={<AppChat shareToken={shared ? 'token' : ''} />} />
      <Route path="/app/:fid/:type" element={<div data-testid="app-empty" />} />
    </Routes>
  </MemoryRouter></RecoilRoot>);
}
function state() { return JSON.parse(screen.getByTestId('state').textContent || '{}'); }
beforeEach(() => { jest.clearAllMocks(); jest.mocked(getChatHistoryApi).mockResolvedValue([]); });

it.each([[false, 5], [true, 5], [false, 10], [true, 10]])('clears a deleted link and replaces it with the app empty route (cache=%s, type=%s)', async (cached, type) => {
  jest.mocked(getChatHistoryApi).mockRejectedValue(deletedError);
  setup({ cached: Boolean(cached), type: Number(type) });
  expect(screen.queryByTestId('chat-ready')).toBeNull();
  await screen.findByTestId('app-empty');
  expect(state()).toEqual({ path: `/app/app/${type}?origin=apps`, state: { appSurfaceReturn: '/apps', fromDelete: true },
    chatId: '', chats: ['other'], running: ['other'], conversations: ['other'] });
  expect(closeAppChatWebSocket).toHaveBeenCalledWith('deleted');
  expect(mockToast).toHaveBeenCalledWith(expect.objectContaining({ message: deletedError.message }));
  expect(showApiError).not.toHaveBeenCalled();
});

it('keeps a valid empty history available for a new draft', async () => {
  setup();
  await screen.findByTestId('chat-ready');
  expect(state().chatId).toBe('deleted');
  expect(mockToast).not.toHaveBeenCalled();
});

it.each([{ status_code: 500 }, { response: { status: 503 } }])('shows the illustrated service state for %j and retries in place', async cause => {
  const error = normalizeApiError(cause, { message: 'Server error' });
  jest.mocked(getChatHistoryApi).mockRejectedValueOnce(error);
  setup();
  const alert = await screen.findByRole('alert');
  expect(alert.querySelector('svg')).not.toBeNull();
  expect(alert.textContent).toContain('com_app.service_maintenance_title');
  expect(screen.getByText('com_app.service_maintenance')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
  await screen.findByTestId('chat-ready');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(state().path).toBe('/app/deleted/app/5?origin=apps');
});

it('keeps ordinary errors retryable', async () => {
  const error = new Error('Network unavailable');
  jest.mocked(getChatHistoryApi).mockRejectedValueOnce(error);
  setup();
  await screen.findByRole('alert');
  expect(screen.getByText(error.message)).toBeTruthy();
  expect(showApiError).toHaveBeenCalledWith(error);
  fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
  await screen.findByTestId('chat-ready');
  expect(state().chatId).toBe('deleted');
});

it.each(['resolve', 'reject'])('ignores an old history request after switching conversations (%s)', async outcome => {
  let finish!: () => void;
  jest.mocked(getChatHistoryApi).mockImplementationOnce(() => new Promise((resolve, reject) => {
    finish = () => outcome === 'reject' ? reject(deletedError) : resolve([]);
  }));
  setup();
  await waitFor(() => expect(getChatHistoryApi).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('button', { name: 'Switch conversation' }));
  await screen.findByTestId('chat-ready');
  await act(async () => { finish(); });
  expect(state().chatId).toBe('other');
  expect(state().path).toBe('/app/other/app/5');
  expect(state().chats).toEqual(['other']);
  expect(closeAppChatWebSocket).not.toHaveBeenCalled();
  expect(mockToast).not.toHaveBeenCalled();
});

it('shows an unavailable shared conversation without opening a private editable chat', async () => {
  jest.mocked(getChatHistoryApi).mockRejectedValue(deletedError);
  setup({ cached: true, shared: true });
  await screen.findByRole('alert');
  expect(state().chatId).toBe('');
  expect(state().path).toBe('/app/deleted/app/5?origin=apps');
  expect(screen.queryByTestId('chat-ready')).toBeNull();
  expect(showApiError).toHaveBeenCalledWith(deletedError);
});
