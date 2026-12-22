import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query';
import { useState } from 'react';
import { Content, Root, Trigger } from '@radix-ui/react-dropdown-menu';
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
  const [open] = useState(openInitially);
  const saved = useConversationKnowledge(mockIdentity.user.id, conversation);
  const access = useKnowledgeSpaceAccess(saved.selectedOrgKbs, saved.restoredKnowledge, `chat:${conversation}`);
  return <>
    <output aria-label="selected">{access.available.map((item) => item.name).join(',')}</output>
    <output aria-label="blocked">{String(access.blocked)}</output>
    <output aria-label="access-message">{access.message}</output>
    <input aria-label="composer" />
    {open && <Root defaultOpen modal={false}>
      <Trigger>Resources</Trigger>
      <Content><KnowledgeSpaceDialog value={access.available as KnowledgeItem[]} onChange={saved.setSelectedOrgKbs} /></Content>
    </Root>}
  </>;
}

function setup(props = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
    logger: { log: jest.fn(), warn: jest.fn(), error: jest.fn() } });
  const view = render(<QueryClientProvider client={client}><ChatSelection {...props} /></QueryClientProvider>);
  return { ...view, client };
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
  fireEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Policy' }));
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Product' }));
  expect(screen.queryByText('knowledgeAccess.checking')).not.toBeInTheDocument();
  expect(screen.getByLabelText('selected')).toHaveTextContent('Policy,Product');
}

test('the real visible-list picker applies selections without a second permission request', async () => {
  const { client } = setup();
  await selectListedSpaces();
  expect(screen.getByLabelText('blocked')).toHaveTextContent('false');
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

test('picking another space and focusing the composer do not recheck historical spaces', async () => {
  localStorage.setItem('bs-conversation:7:knowledge:new:chat', JSON.stringify([
    { id: '14', name: 'Policy', type: 'space' },
  ]));
  jest.mocked(checkResourceAction).mockResolvedValue({ allowed: true });
  setup();
  await waitFor(() => expect(screen.getByLabelText('blocked')).toHaveTextContent('false'));
  fireEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Product' }));
  await act(async () => {
    screen.getByRole('textbox', { name: 'composer' }).focus();
    focusManager.setFocused(false);
    focusManager.setFocused(true);
  });
  expect(screen.getByLabelText('selected')).toHaveTextContent('Policy,Product');
  expect(checkResourceAction).toHaveBeenCalledTimes(1);
});

test('selecting a space from the current visible list replaces a denied historical choice', async () => {
  localStorage.setItem('bs-conversation:7:knowledge:new:chat', JSON.stringify([
    { id: '14', name: 'Policy', type: 'space' },
  ]));
  setup();
  await waitFor(() => expect(screen.getByLabelText('access-message')).toHaveTextContent('knowledgeAccess.revoked'));
  expect(screen.getByLabelText('selected')).toBeEmptyDOMElement();
  fireEvent.click(await screen.findByRole('menuitemcheckbox', { name: 'Policy' }));
  expect(screen.getByLabelText('selected')).toHaveTextContent('Policy');
  expect(screen.getByLabelText('blocked')).toHaveTextContent('false');
  expect(screen.getByLabelText('access-message')).toBeEmptyDOMElement();
  expect(checkResourceAction).toHaveBeenCalledTimes(1);
});
