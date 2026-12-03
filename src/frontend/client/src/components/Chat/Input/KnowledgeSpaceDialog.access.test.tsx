import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { useState } from 'react';
import { checkResourceAction } from '~/api/permission';
import { getVisibleSpacesPageApi, getVisibleSpacesTenant } from '~/api/knowledgeVisible';
import { useConversationKnowledge } from '~/hooks/useConversationKnowledge';
import { useKnowledgeSpaceAccess } from '~/hooks/useKnowledgeSpaceAccess';
import { KnowledgeSpaceDialog } from './KnowledgeSpaceDialog';
import type { KnowledgeItem } from './knowledgeTypes';

let mockIdentity = { user: { id: '7' }, token: 'first-session', isAuthenticated: true };
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => mockIdentity }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/hooks/useLocalize', () => ({ __esModule: true, default: () => (key: string) => key }));
jest.mock('~/api/permission', () => ({ checkResourceAction: jest.fn() }));
jest.mock('~/api/knowledgeVisible', () => ({
  getVisibleSpacesPageApi: jest.fn(), getVisibleSpacesTenant: jest.fn(),
}));
jest.mock('@bisheng/ui', () => ({
  Modal: ({ children, footer }) => <div role="dialog">{children}{footer}</div>,
  SearchInput: ({ clearLabel, ...props }) => { void clearLabel; return <input {...props} />; },
  Button: ({ color, variant, loading, ...props }) => { void color; void variant; void loading; return <button {...props} />; },
  Checkbox: ({ onCheckedChange, ...props }) => <input type="checkbox" {...props} onChange={onCheckedChange} />,
}));

function ChatSelection({ openInitially = true, conversation = 'new' }) {
  const [open, setOpen] = useState(openInitially);
  const saved = useConversationKnowledge(mockIdentity.user.id, conversation);
  const access = useKnowledgeSpaceAccess(saved.selectedOrgKbs, `chat:${conversation}`);
  return <>
    <output aria-label="selected">{access.available.map((item) => item.name).join(',')}</output>
    <output aria-label="blocked">{String(access.blocked)}</output>
    <output aria-label="verifying">{String(access.verifying)}</output>
    <output aria-label="access-message">{access.message}</output>
    <button onClick={() => saved.setSelectedOrgKbs((current) => current.slice(0, 1))}>retain-first</button>
    {open && <KnowledgeSpaceDialog value={saved.selectedOrgKbs as KnowledgeItem[]} onConfirm={saved.setSelectedOrgKbs}
      onClose={() => setOpen(false)} />}
  </>;
}

function setup(props = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } },
    logger: { log: jest.fn(), warn: jest.fn(), error: jest.fn() } });
  const view = render(<QueryClientProvider client={client}><ChatSelection {...props} /></QueryClientProvider>);
  return { ...view, client, rerenderChat: () => view.rerender(
    <QueryClientProvider client={client}><ChatSelection {...props} /></QueryClientProvider>),
  };
}

beforeEach(() => {
  localStorage.clear();
  mockIdentity = { user: { id: '7' }, token: 'first-session', isAuthenticated: true };
  jest.mocked(getVisibleSpacesTenant).mockReset().mockResolvedValue(101);
  jest.mocked(getVisibleSpacesPageApi).mockReset().mockImplementation(async () => ({
    data: [{ id: '14', name: 'Policy' }, { id: '15', name: 'Product' }],
    has_more: false, next_cursor: null, page_size: 50,
  } as Awaited<ReturnType<typeof getVisibleSpacesPageApi>>));
  jest.mocked(checkResourceAction).mockReset().mockResolvedValue({ allowed: false });
  focusManager.setFocused(true);
});
afterEach(() => focusManager.setFocused(undefined));

async function selectListedSpaces() {
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Policy' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Product' }));
  expect(screen.getByRole('button', { name: 'dshChat.confirmKnowledge' })).toBeEnabled();
  expect(screen.queryByText('knowledgeAccess.checking')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'dshChat.confirmKnowledge' }));
  expect(screen.getByLabelText('selected')).toHaveTextContent('Policy,Product');
}

test('the real visible-list picker confirms into the composer without a second permission request', async () => {
  const { client } = setup();
  await selectListedSpaces();
  expect(screen.getByLabelText('blocked')).toHaveTextContent('false');
  expect(screen.getByLabelText('verifying')).toHaveTextContent('false');
  expect(checkResourceAction).not.toHaveBeenCalled();
  expect(getVisibleSpacesPageApi).toHaveBeenCalledTimes(1);
  expect(JSON.stringify(client.getQueryCache().getAll().map((query) => query.queryKey))).not.toContain('first-session');
  expect(localStorage.getItem('bs-conversation:7:knowledge:new:chat')).toBe(JSON.stringify([
    { id: '14', name: 'Policy', type: 'space' }, { id: '15', name: 'Product', type: 'space' },
  ]));
});

test('JSON-restored selections still check access and exclude revoked spaces', async () => {
  const first = setup();
  await selectListedSpaces();
  first.unmount();
  setup({ openInitially: false });
  await waitFor(() => expect(screen.getByLabelText('access-message')).toHaveTextContent('knowledgeAccess.revoked'));
  expect(screen.getByLabelText('blocked')).toHaveTextContent('true');
  expect(screen.getByLabelText('selected')).toBeEmptyDOMElement();
  expect(checkResourceAction).toHaveBeenCalledTimes(2);
});

test('an identical list refreshed on focus renews expired hints on the displayed items', async () => {
  setup();
  await screen.findByRole('checkbox', { name: 'Policy' });
  const refreshedAt = Date.now() + 31_000;
  jest.spyOn(Date, 'now').mockReturnValue(refreshedAt);
  act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
  await waitFor(() => expect(getVisibleSpacesPageApi).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Policy' }).closest('div[aria-busy]'))
    .toHaveAttribute('aria-busy', 'false'));
  await selectListedSpaces();
  expect(screen.getByLabelText('blocked')).toHaveTextContent('false');
  expect(screen.getByLabelText('verifying')).toHaveTextContent('false');
  expect(checkResourceAction).not.toHaveBeenCalled();
});

test.each(['user', 'token'])('changing %s cannot reuse live selections from the previous identity', async (field) => {
  const view = setup();
  await selectListedSpaces();
  mockIdentity = field === 'user'
    ? { ...mockIdentity, user: { id: '7' } }
    : { ...mockIdentity, token: 'second-session' };
  view.rerenderChat();
  await waitFor(() => expect(screen.getByLabelText('access-message')).toHaveTextContent('knowledgeAccess.revoked'));
  expect(screen.getByLabelText('selected')).toBeEmptyDOMElement();
  expect(checkResourceAction).toHaveBeenCalledTimes(2);
});

test('returning focus revalidates freshly listed selections and handles a subsequent revocation', async () => {
  setup();
  await selectListedSpaces();
  act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
  await waitFor(() => expect(screen.getByLabelText('access-message')).toHaveTextContent('knowledgeAccess.revoked'));
  expect(checkResourceAction).toHaveBeenCalledTimes(2);
  expect(screen.getByLabelText('blocked')).toHaveTextContent('true');
  fireEvent.click(screen.getByRole('button', { name: 'retain-first' }));
  expect(screen.getByLabelText('selected')).toBeEmptyDOMElement();
  expect(screen.getByLabelText('access-message')).toHaveTextContent('knowledgeAccess.revoked');
  expect(checkResourceAction).toHaveBeenCalledTimes(2);
});
