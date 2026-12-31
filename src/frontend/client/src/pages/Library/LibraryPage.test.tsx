import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { getLibraryDownload, listLibrary, type LibraryItem, type LibraryList } from '~/api/library';
import { triggerUrlDownload } from '~/pages/knowledge/knowledgeUtils';
import { LibraryPage } from './LibraryPage';

let mockUser = { id: 1, tenant_id: 1, has_workbench: true };
let mockSignedIn = true;
const mockStartChat = jest.fn();
jest.mock('~/components/Nav/NewChat', () => ({ useStartNewChat: () => mockStartChat }));
const mockToast = jest.fn();
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: mockUser, isAuthenticated: mockSignedIn }),
  useLocalize: () => (key: string, values?: { n?: number; used?: string; total?: string }) => {
    if (key === 'com_library.usage') return `${values?.used} / ${values?.total}`;
    return values?.n == null ? key : `${key} ${values.n}`;
  },
}));
jest.mock('~/hooks/useClientEnvironment', () => ({ useClientLayout: () => ({ identity: { channel: 'web' } }) }));
jest.mock('~/utils/platformAdminUrl', () => ({ getPlatformAdminPanelUrl: () => '' }));
jest.mock('~/api/library', () => ({ listLibrary: jest.fn(), getLibraryDownload: jest.fn() }));
const mockQuota = jest.fn();
jest.mock('~/api/quota', () => ({ getEffectiveQuotaApi: () => mockQuota() }));
jest.mock('~/api/messageExport', () => ({}));
jest.mock('~/utils/files', () => ({ formatBytes: () => '' }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockToast }) }));
jest.mock('~/common', () => ({ NotificationSeverity: { ERROR: 'error' } }));
jest.mock('~/pages/Subscription/Article/AddToKnowledgeModal', () => ({}));
jest.mock('~/pages/knowledge/knowledgeUtils', () => ({ triggerUrlDownload: jest.fn() }));
jest.mock('@bisheng/api-client', () => ({ isApiError: () => false }));
jest.mock('@bisheng/file-viewers/knowledge-artwork', () => ({ KnowledgeFileArtwork: () => null }));
jest.mock('bisheng-icons', () => ({ Outlined: new Proxy({}, { get: () => () => null }) }));
jest.mock('@bisheng/ui', () => ({
  EmptyStateIllustration: () => null,
  StateView: ({ title, description, action }: Record<string, ReactNode>) => <div>{title}{description}{action}</div>,
  SearchInput: ({ value, onChange }: React.InputHTMLAttributes<HTMLInputElement>) => <input value={value} onChange={onChange} />,
  DropdownItem: ({ children, onSelect }: { children: ReactNode; onSelect: () => void }) => <button onClick={onSelect}>{children}</button>,
  Tooltip: ({ children }: { children: ReactNode }) => children,
  DropdownSeparator: () => null,
  Dropdown: ({ menu }: { menu: ReactNode }) => menu,
  Button: ({ children, onClick, 'aria-label': label }: { children: ReactNode; onClick: () => void; 'aria-label': string }) =>
    <button aria-label={label} onClick={onClick}>{children}</button>,
}));

const file: LibraryItem = {
  entry_id: 'one', revision: 'r1', name: 'A.docx', source: 'chat', size_bytes: null,
  modified_at: '2026-10-01T00:00:00.000Z', actions: ['download'],
};
const page = (items: LibraryItem[], next_cursor: string | null = null): LibraryList =>
  ({ items, next_cursor, history_state: 'complete' });
const list = jest.mocked(listLibrary);
function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { refetchOnWindowFocus: false } },
    logger: { log: jest.fn(), warn: jest.fn(), error: jest.fn() },
  });
  const tree = () => (
    <QueryClientProvider client={client}><MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><LibraryPage /></MemoryRouter></QueryClientProvider>
  );
  const result = render(tree());
  return () => result.rerender(tree());
}
beforeEach(() => {
  mockUser = { id: 1, tenant_id: 1, has_workbench: true };
  mockSignedIn = true;
  list.mockReset();
  mockQuota.mockReset().mockResolvedValue([]);
});

it.each([false, true])('uses the Work actions for knowledge copy (%s) and keeps download and removal', async (supported) => {
  list.mockResolvedValueOnce(page([{
    ...file, source: 'work', name: supported ? 'notes.md' : 'backup.zip',
    actions: supported ? ['download', 'copy', 'remove'] : ['download', 'remove'],
  }]));
  setup();
  expect(await screen.findByLabelText('com_library.download')).toBeInTheDocument();
  expect(screen.getByText('com_library.remove')).toBeInTheDocument();
  expect(!!screen.queryByText('com_library.copy')).toBe(supported);
});

it('deduplicates overlapping pages by entry, keeps same-name deliveries and resets the cursor on sort', async () => {
  list.mockResolvedValueOnce(page([file], 'next'))
    .mockResolvedValueOnce(page([file, { ...file, entry_id: 'two' }]))
    .mockResolvedValueOnce(page([{ ...file, name: 'B.docx' }]));
  setup();
  fireEvent.click(await screen.findByText('com_library.loadMore'));
  await waitFor(() => expect(screen.getAllByText(file.name)).toHaveLength(2));
  expect(list.mock.calls[1][1]).toBe('next');
  fireEvent.click(screen.getByText('com_library.modified'));
  expect(await screen.findByText('B.docx')).toBeInTheDocument();
  expect(list.mock.calls[2].slice(0, 2)).toEqual([{ q: '', source: 'all', order: 'asc' }, undefined]);
});

it.each([{ id: 2, tenant_id: 1 }, { id: 1, tenant_id: 2 }])('cancels old downloads on identity change %o', async user => {
  list.mockResolvedValueOnce(page([file])).mockResolvedValueOnce(page([]));
  let finish!: (url: string) => void;
  jest.mocked(getLibraryDownload).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const rerender = setup();
  fireEvent.click(await screen.findByLabelText('com_library.download'));
  mockUser = { ...mockUser, ...user };
  rerender();
  expect(screen.queryByText(file.name)).toBeNull();
  expect(jest.mocked(getLibraryDownload).mock.calls[0][1].aborted).toBe(true);
  await act(async () => finish('/obsolete'));
  expect(await screen.findByText('com_library.empty')).toBeInTheDocument();
  expect(triggerUrlDownload).not.toHaveBeenCalled();
});

it('does not fetch while signed out, and distinguishes a service failure from an empty list', async () => {
  mockSignedIn = false;
  list.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(page([]));
  const rerender = setup();
  expect(list).not.toHaveBeenCalled();
  mockSignedIn = true;
  rerender();
  expect(await screen.findByRole('alert')).toHaveTextContent('com_library.loadFailed');
  expect(screen.queryByText('com_library.empty')).toBeNull();
  fireEvent.click(screen.getByText('com_ui_retry'));
  expect(await screen.findByText('com_library.empty')).toBeInTheDocument();
});

it('refreshes a completed library and storage usage on focus after a desktop upload or removal', async () => {
  const work = { ...file, source: 'work' as const };
  list.mockResolvedValueOnce(page([])).mockResolvedValueOnce(page([work])).mockResolvedValueOnce(page([]));
  const quota = (used: number) => [{ resource_type: 'knowledge_space_file', user_used: used, effective: 5 }];
  mockQuota.mockResolvedValueOnce(quota(0)).mockResolvedValueOnce(quota(1)).mockResolvedValueOnce(quota(0));
  setup();
  expect(await screen.findByText('com_library.empty')).toBeInTheDocument();
  expect(await screen.findByText('0 GB / 5 GB')).toBeInTheDocument();
  fireEvent.focus(window);
  expect(await screen.findByText(file.name)).toBeInTheDocument();
  expect(await screen.findByText('1 GB / 5 GB')).toBeInTheDocument();
  fireEvent.focus(window);
  expect(await screen.findByText('com_library.empty')).toBeInTheDocument();
  expect(await screen.findByText('0 GB / 5 GB')).toBeInTheDocument();
  expect(screen.queryByText(file.name)).toBeNull();
  expect(list).toHaveBeenCalledTimes(3);
});

it('resumes an empty page on demand and never polls every loaded page during backfill', async () => {
  jest.useFakeTimers();
  try {
    list.mockResolvedValueOnce({ ...page([], 'resume.token'), history_state: 'syncing' })
      .mockResolvedValueOnce({ ...page([file]), history_state: 'syncing' })
      .mockResolvedValueOnce(page([{ ...file, name: 'fresh.docx' }]));
    setup();
    const more = await screen.findByText('com_library.loadMore');
    expect(screen.queryByText('com_library.empty')).toBeNull();
    await act(async () => { jest.advanceTimersByTime(30000); });
    expect(list).toHaveBeenCalledTimes(1);
    fireEvent.click(more);
    await screen.findByText(file.name);
    expect(list.mock.calls[1][1]).toBe('resume.token');
    fireEvent.click(screen.getByText('com_library.refresh'));
    await screen.findByText('fresh.docx');
    expect(list).toHaveBeenCalledTimes(3);
    expect(list.mock.calls[2][1]).toBeUndefined();
  } finally {
    jest.useRealTimers();
  }
});

it('only offers a new chat in an entirely empty library', async () => {
  list.mockResolvedValue(page([]));
  setup();
  expect(await screen.findByText('com_library.empty')).toBeVisible();
  expect(screen.getByRole('table')).toBeVisible();
  expect(screen.getByRole('textbox')).toBeVisible();
  expect(screen.queryByText('com_library.hint')).toBeNull();
  expect(screen.getByRole('main')).toHaveTextContent('com_library.chatHint');
  expect(screen.getByRole('main')).toHaveTextContent('com_library.workHint');
  expect(screen.getByText('com_library.count 0')).toBeVisible();
  expect(screen.getByText('com_library.viewUsage')).toBeVisible();
  fireEvent.click(screen.getByText('com_nav_start_new_chat'));
  expect(mockStartChat).toHaveBeenCalledTimes(1);
});

it('does not suggest uploading Work files in an empty chat filter', async () => {
  list.mockResolvedValue(page([]));
  setup();
  await screen.findByText('com_library.empty');
  fireEvent.click(screen.getByText('com_library.chat'));
  expect(await screen.findByText('com_library.emptyChat')).toBeVisible();
  expect(screen.getByRole('main')).toHaveTextContent('com_library.chatHint');
  expect(screen.getByRole('main')).not.toHaveTextContent('com_library.workHint');
});

it('keeps controls and distinguishes a source with no files from a search miss', async () => {
  list.mockImplementation(async ({ source, q }) => page(source === 'work' || q ? [] : [file]));
  setup();
  await screen.findByText(file.name);
  const search = screen.getByRole('textbox');
  const header = screen.getByText('com_library.modified');
  const usage = screen.getByText('com_library.viewUsage');
  const expectStableControls = () => {
    expect(screen.queryByText('com_library.hint')).toBeNull();
    for (const element of [search, header, usage]) expect(element).toBeVisible();
  };
  expect(screen.getByText('com_library.count 1')).toBeVisible();
  let finish!: (result: LibraryList) => void;
  list.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByText('com_library.work'));
  await screen.findByText('com_list_loading');
  expectStableControls();
  await act(async () => finish(page([])));
  expect(await screen.findByText('com_library.emptyWork')).toBeVisible();
  expect(screen.getByRole('main')).toHaveTextContent('com_library.workHint');
  expectStableControls();
  expect(screen.getByText('com_library.count 0')).toBeVisible();
  expect(screen.queryByText('com_nav_start_new_chat')).toBeNull();
  fireEvent.click(screen.getByText('com_library.viewAll'));
  await screen.findByText(file.name);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'missing' } });
  expect(await screen.findByText('com_library.noMatch')).toBeVisible();
  expect(screen.getByRole('main')).not.toHaveTextContent('com_library.workHint');
  expectStableControls();
  expect(screen.getByText('com_library.count 0')).toBeVisible();
  fireEvent.click(screen.getByText('com_library.clear'));
  expect(await screen.findByText(file.name)).toBeVisible();
});
