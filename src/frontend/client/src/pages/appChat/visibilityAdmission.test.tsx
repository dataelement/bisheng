import { lazy } from 'react';
import { act, render, screen, waitFor } from 'test/layout-test-utils';
import { getAssistantDetailApi, getChatHistoryApi, getFlowApi } from '~/api/apps';
import { checkResourceAction } from '~/api/permission';
import { AppChatLoadingBoundary } from './AppChatLoading';
import AppChat from './index';

const mockNavigate = jest.fn();
const mockToast = jest.fn();
jest.mock('react-router-dom', () => ({
  useParams: () => ({}), useNavigate: () => mockNavigate, useLocation: () => ({ search: '', state: null }),
  BrowserRouter: ({ children }: { children: React.ReactNode }) => children,
}));
jest.mock('~/hooks/AuthContext', () => ({
  AuthContextProvider: ({ children }: { children: React.ReactNode }) => children,
}));
jest.mock('~/api/permission', () => ({ checkResourceAction: jest.fn() }));
jest.mock('~/api/apps', () => ({
  getAssistantDetailApi: jest.fn(), getChatHistoryApi: jest.fn(), getFlowApi: jest.fn(),
}));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockToast }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/store', () => ({ __esModule: true, default: jest.requireActual('~/store/misc').default }));
jest.mock('~/api/request', () => ({ showApiError: jest.fn() }));
jest.mock('./ChatView', () => ({ __esModule: true, default: () => <div data-testid="app-chat-ready" /> }));
jest.mock('./useWebsocket', () => ({ closeAppChatWebSocket: jest.fn() }));

beforeEach(() => {
  jest.clearAllMocks();
  (getFlowApi as jest.Mock).mockResolvedValue({ data: { id: 'app-1', name: 'Workflow', flow_type: 10 } });
  (getAssistantDetailApi as jest.Mock).mockResolvedValue({ data: { id: 'app-1', name: 'Assistant', flow_type: 5 } });
  (getChatHistoryApi as jest.Mock).mockResolvedValue([]);
});

it.each([5, 10])('keeps the same skeleton from lazy loading through history for app type %s', async type => {
  jest.useFakeTimers();
  try {
    let loadPage!: () => void;
    let loadHistory!: () => void;
    const LazyChat = lazy(() => new Promise<{ default: typeof AppChat }>(resolve => {
      loadPage = () => resolve({ default: AppChat });
    }));
    jest.mocked(checkResourceAction).mockResolvedValue({ allowed: true });
    jest.mocked(getChatHistoryApi).mockImplementationOnce(() => new Promise(resolve => {
      loadHistory = () => resolve([]);
    }));
    const { container } = render(
      <AppChatLoadingBoundary>
        <LazyChat chatId="conversation-1" flowId="app-1" flowType={String(type)} />
      </AppChatLoadingBoundary>,
    );
    act(() => jest.advanceTimersByTime(299));
    expect(screen.queryByRole('status')).toBeNull();
    act(() => jest.advanceTimersByTime(1));
    const status = screen.getByRole('status');
    expect(status).toHaveTextContent('dshChat.loadingConversation');
    expect(container.querySelector('.dsh-chat-content [data-slot="skeleton"]')).toBeInTheDocument();
    expect(container.querySelector('.dsh-chat-composer [data-slot="skeleton"]')).toBeInTheDocument();
    await act(async () => { loadPage(); });
    expect(screen.getByRole('status')).toBe(status);
    expect(screen.queryByTestId('app-chat-ready')).toBeNull();
    await act(async () => { loadHistory(); });
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByTestId('app-chat-ready')).toBeInTheDocument();
  } finally {
    jest.useRealTimers();
  }
});

it.each([[10, 'workflow'], [5, 'assistant']])('opens visible app type %s', async (type, resourceType) => {
  (checkResourceAction as jest.Mock).mockResolvedValue({ allowed: true });
  render(<AppChat chatId="conversation-1" flowId="app-1" flowType={String(type)} />);
  await screen.findByTestId('app-chat-ready');
  expect(checkResourceAction).toHaveBeenCalledWith({ resource_type: resourceType, resource_id: 'app-1', action: 'visible' });
  expect(mockNavigate).not.toHaveBeenCalled();
});

it.each([10, 5])('rejects invisible app type %s before loading details or messages', async (type) => {
  (checkResourceAction as jest.Mock).mockResolvedValue({ allowed: false });
  render(<AppChat chatId="conversation-1" flowId="app-1" flowType={String(type)} />);
  await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/apps', { replace: true }));
  expect(getFlowApi).not.toHaveBeenCalled();
  expect(getAssistantDetailApi).not.toHaveBeenCalled();
  expect(getChatHistoryApi).not.toHaveBeenCalled();
  expect(mockToast).toHaveBeenCalled();
});
