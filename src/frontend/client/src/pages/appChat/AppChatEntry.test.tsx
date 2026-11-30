import { StrictMode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
// eslint-disable-next-line no-restricted-imports -- Existing app-chat state is required for this routing regression.
import { RecoilRoot } from 'recoil';
import { getAppConversationsApi } from '~/api/apps';
import AppChatEntry from './AppChatEntry';

jest.mock('~/api/apps', () => ({ getAppConversationsApi: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/utils', () => ({ generateUUID: () => 'new-chat' }));
jest.mock('./components/ChatEmptyState', () => ({ ChatEmptyState: () => null }));
jest.mock('./AdvisorConversationShell', () => ({ advisorEntryScene: () => 'transport', AdvisorConversationLoading: () => <div>Connecting</div> }));

it('ignores the pending app conversation when the user has returned to procurement', async () => {
  let resolveConversations!: (result: Awaited<ReturnType<typeof getAppConversationsApi>>) => void;
  jest.mocked(getAppConversationsApi).mockReturnValue(new Promise(resolve => {
    resolveConversations = resolve;
  }));

  render(
    <RecoilRoot>
      <MemoryRouter initialEntries={['/app/transport/5?returnTo=%2Fapps']}>
        <Routes>
          <Route path="/app/:fid/:type" element={<><Link to="/procurement">Back</Link><AppChatEntry /></>} />
          <Route path="/app/:conversationId/:fid/:type" element={<h1>App conversation</h1>} />
          <Route path="/procurement" element={<h1>Procurement</h1>} />
        </Routes>
      </MemoryRouter>
    </RecoilRoot>,
  );

  expect(getAppConversationsApi).toHaveBeenCalledWith('transport', 1, 100);
  fireEvent.click(screen.getByRole('link', { name: 'Back' }));
  await act(async () => {
    resolveConversations({ data: { list: [{ chat_id: 'earlier-chat' }] } } as Awaited<ReturnType<typeof getAppConversationsApi>>);
  });

  expect(screen.getByRole('heading', { name: 'Procurement' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'App conversation' })).not.toBeInTheDocument();
});

it('starts a fresh app conversation for the question submitted from procurement', async () => {
  jest.mocked(getAppConversationsApi).mockClear();
  function Destination() {
    const { pathname, state } = useLocation();
    return <output>
      {pathname} {state.advisorInitialMessage.chatId} {state.advisorInitialMessage.text}
    </output>;
  }

  render(
    <StrictMode>
      <RecoilRoot>
        <MemoryRouter initialEntries={[{
          pathname: '/app/transport/5',
          search: '?returnTo=%2Fprocurement',
          state: { advisorQuestion: 'Check this waybill' },
        }]}>
          <Routes>
            <Route path="/app/:fid/:type" element={<AppChatEntry />} />
            <Route path="/app/:conversationId/:fid/:type" element={<Destination />} />
          </Routes>
        </MemoryRouter>
      </RecoilRoot>
    </StrictMode>,
  );

  expect(await screen.findByRole('status')).toHaveTextContent('/app/new-chat/transport/5 new-chat Check this waybill');
  expect(getAppConversationsApi).not.toHaveBeenCalled();
});
