import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createInstance } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import { MemoryRouter } from 'react-router-dom';
import userEvent from '@testing-library/user-event';
import type { KnowledgeSpace } from '~/api/knowledge';
import type { TUser } from '~/types/chat';
import translation from '~/locales/en/translation.json';
import { KnowledgeHomePage } from '../../KnowledgeHomePage';

jest.mock('./componentMode', () => ({ USE_PRODUCT_COMPONENTS: false }));
jest.mock('@bisheng/ui', () => ({
  ...jest.requireActual('../../../../../../packages/ui/src/components/Skeleton'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Avatar'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Tooltip/Tooltip.tsx'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Tabs/Tabs.tsx'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Button/Button.tsx'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Dropdown/Dropdown.tsx'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Select/Select.tsx'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/StateView/StateView.tsx'),
  ...jest.requireActual('../../../../../../packages/ui/src/components/Illustration/EmptyStateIllustration.tsx'),
}));

const mockCreatorInfo = jest.fn();
const mockPage = jest.fn();
const mockSearch = jest.fn();
let mockUsePages = false;
const mockExitStatus = jest.fn();
jest.mock('~/api/knowledgeSpaceExit', () => ({ resolveSpaceExitScope: async () => '42', getSpaceExitStatus: (...args: unknown[]) => mockExitStatus(...args) }));
const mockPin = jest.fn();
const mockDelete = jest.fn();
const mockUpdate = jest.fn();
const mockLeave = jest.fn();
const mockConfirm = jest.fn();
const mockEnsurePermissions = jest.fn();
const mockRetry = jest.fn();
let mockPermissions: Record<string, string[]> = {};
let mockLoading = false;
let mockError: Error | null = null;
let mockPermissionLoading = false;
let mockData: { mine: KnowledgeSpace[]; joined: KnowledgeSpace[]; department: KnowledgeSpace[] };
let mockUser: Pick<TUser, 'id' | 'username' | 'avatar'>;

jest.mock('~/api/knowledge', () => ({ searchKnowledgeSpaces: (...args: unknown[]) => mockSearch(...args), getKnowledgeSpacePage: (...args: unknown[]) => mockPage(...args), SpaceSortType: { UPDATE_TIME: 'update_time' }, getSpaceInfoApi: (...args: unknown[]) => mockCreatorInfo(...args) }));
jest.mock('~/api/request', () => ({ showApiError: jest.fn() }));
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: mockUser }),
  useWorkbenchMenuNames: () => ({ knowledge: 'Knowledge spaces' }),
  useLocalize: () => (key: string) => key,
}));
jest.mock('~/Providers', () => ({ useConfirm: () => mockConfirm }));
jest.mock('bisheng-icons', () => ({ ...jest.requireActual('bisheng-icons'), Outlined: {
  ...jest.requireActual('bisheng-icons').Outlined,
  Edit: () => <svg />, Delete: () => <svg />, Plus: () => <svg />, More: () => <svg />, Pin: () => <svg />, People: () => <svg />,
} }));
jest.mock('../../hooks/useKnowledgeSpaceLists', () => ({ useKnowledgeSpaceLists: (options: unknown) => mockUsePages
  ? jest.requireActual('../../hooks/useKnowledgeSpaceLists').useKnowledgeSpaceLists(options)
  : ({
  mine: { data: mockData.mine, isLoading: mockLoading },
  joined: { data: mockData.joined, isLoading: mockLoading },
  department: { data: mockData.department, isLoading: mockLoading },
  error: mockError, retry: mockRetry,
}) }));
jest.mock('../../hooks/useKnowledgeSpacePermissions', () => ({ useKnowledgeSpaceActions: () => ({
  actions: mockPermissions, ensureSpaceActions: mockEnsurePermissions,
  isSpaceActionsPending: () => mockPermissionLoading,
}) }));
jest.mock('../../hooks/useSpaceActions', () => ({ useSpaceActions: () => ({
  handleUpdateSpace: mockUpdate, handlePinSpace: mockPin, handleDeleteSpace: mockDelete, handleLeaveSpace: mockLeave,
  deletion: { view: null },
}) }));

function row(id: string, name: string, date = '2026-01-01'): KnowledgeSpace {
  return { id, name, creator: '', creatorId: '', memberCount: 0, fileCount: 0, totalFileCount: 0,
    visibility: 'private' as KnowledgeSpace['visibility'], role: 'member' as KnowledgeSpace['role'],
    isPinned: false, createdAt: date, updatedAt: date, tags: [], isReleased: false };
}
const callbacks = { onSpaceSelect: jest.fn(), onSpaceSettings: jest.fn(), onCreateSpace: jest.fn(), onKnowledgeSquare: jest.fn() };
function mount(path = '/knowledge') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const page = () => <MemoryRouter initialEntries={[path]}>
    <QueryClientProvider client={client}>
      <KnowledgeHomePage {...callbacks} />
    </QueryClientProvider>
  </MemoryRouter>;
  const view = render(page());
  return { ...view, refresh: () => view.rerender(page()) };
}

beforeEach(() => {
  window.localStorage.clear();
  mockUsePages = false;
  mockPage.mockReset();
  mockSearch.mockReset().mockResolvedValue({ rows: [] });
  mockExitStatus.mockReset();
  mockExitStatus.mockImplementation(async (id: string) => ({ can_exit: id === '2', reason: id === '2' ? null : 'creator' }));
  mockData = { mine: [row('1', 'Alpha')], joined: [row('2', 'Beta', '2026-02-01'), row('3', 'Department')], department: [row('3', 'Department')] };
  mockUser = { id: 'test-user', username: 'Tester', avatar: '' };
  mockCreatorInfo.mockReset();
  mockPermissions = {}; mockLoading = false; mockError = null; mockPermissionLoading = false;
  mockLeave.mockReset(); mockLeave.mockResolvedValue(undefined); mockConfirm.mockReset();
  mockUpdate.mockReset(); mockUpdate.mockResolvedValue(undefined); mockPin.mockResolvedValue(undefined); mockConfirm.mockResolvedValue(true);
});

it('binds real counts, category filtering, merged sorting and navigation callbacks', async () => {
  mount();
  expect(within(screen.getByRole('tab', { name: 'com_knowledge.home_next.all 3' })).getByText('3')).toBeInTheDocument();
  expect(screen.getAllByRole('article').map((card) => within(card).getByRole('heading').textContent)).toEqual(['Beta', 'Alpha', 'Department']);
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
  fireEvent.click(await screen.findByRole('option', { name: 'com_knowledge.home_next.sort_name' }));
  expect(screen.getAllByRole('article').map((card) => within(card).getByRole('heading').textContent)).toEqual(['Alpha', 'Beta', 'Department']);
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_knowledge.home_next.joined 1' }));
  expect(screen.getAllByRole('article')).toHaveLength(1);
  fireEvent.click(screen.getByRole('link', { name: 'Beta' }));
  expect(callbacks.onSpaceSelect).toHaveBeenCalledWith(mockData.joined[0]);
  fireEvent.click(screen.getByRole('button', { name: 'com_knowledge.create_knowledge_space' }));
  expect(screen.queryByRole('button', { name: 'com_knowledge.home_next.square' })).not.toBeInTheDocument();
  expect(callbacks.onCreateSpace).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('BISHENG team')).not.toBeInTheDocument();
});

it('exposes a real detail link with independent controls and the current list tab', () => {
  mount('/knowledge?tab=joined&source=menu');
  const link = screen.getByRole('link', { name: 'Alpha' });
  const card = link.closest('article')!;
  expect(link).toHaveAttribute('href', '/knowledge/space/1?tab=joined');
  expect(within(link).queryByRole('button')).not.toBeInTheDocument();
  expect(link).not.toContainElement(within(card).getByRole('button', { name: 'com_knowledge.pin_space' }));
  expect(link).not.toContainElement(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }));
});

it.each(['description', 'creator', 'artwork'])('opens from the %s using the existing selection callback', (target) => {
  mockData.mine[0].description = 'Space description';
  mockData.mine[0].creator = 'Space creator';
  mount();
  const link = screen.getByRole('link', { name: 'Alpha' });
  const content = target === 'artwork' ? link.querySelector('img')!
    : within(link).getByText(target === 'description' ? 'Space description' : 'Space creator');
  fireEvent.click(content);
  expect(callbacks.onSpaceSelect).toHaveBeenCalledTimes(1);
  expect(callbacks.onSpaceSelect).toHaveBeenCalledWith(mockData.mine[0]);
});

it.each(['ctrlKey', 'metaKey', 'shiftKey', 'altKey'])('preserves native %s link activation without selecting in this page', (modifier) => {
  mount();
  const link = screen.getByRole('link', { name: 'Alpha' });
  const event = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, [modifier]: true });
  fireEvent(link, event);
  expect(event.defaultPrevented).toBe(false);
  expect(callbacks.onSpaceSelect).not.toHaveBeenCalled();
});

it('activates the card link with Enter', async () => {
  mount();
  const user = userEvent.setup();
  const link = screen.getByRole('link', { name: 'Alpha' });
  act(() => link.focus());
  await user.keyboard('{Enter}');
  expect(callbacks.onSpaceSelect).toHaveBeenCalledTimes(1);
  expect(callbacks.onSpaceSelect).toHaveBeenCalledWith(mockData.mine[0]);
});

it('keeps demo cards on the home route with disabled actions and no detail fetch', () => {
  mockData.mine[0].id = 'demo-space';
  mockData.mine[0].creatorId = 'demo-owner';
  mount('/knowledge?tab=all');
  const link = screen.getByRole('link', { name: 'Alpha' });
  const card = link.closest('article')!;
  expect(link).toHaveAttribute('href', '/knowledge?tab=all');
  expect(within(card).getByRole('button', { name: 'com_knowledge.pin_space' })).toBeDisabled();
  expect(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' })).toBeDisabled();
  expect(mockCreatorInfo).not.toHaveBeenCalled();
  fireEvent.click(link);
  expect(callbacks.onSpaceSelect).toHaveBeenCalledWith(mockData.mine[0]);
});

it('closes the shared menu with Escape without reopening its tooltip or entering the space', async () => {
  mockPermissions = { '1': ['edit'] };
  mount();
  const card = screen.getByRole('link', { name: 'Alpha' }).closest('article')!;
  const more = within(card).getByRole('button', { name: 'com_knowledge.home_next.more' });
  fireEvent.keyDown(more, { key: 'Enter' });
  fireEvent.keyDown(await screen.findByRole('menu'), { key: 'Escape' });
  await waitFor(() => {
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(more).toHaveFocus();
  });
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  expect(callbacks.onSpaceSelect).not.toHaveBeenCalled();
});

it('closes sorting with Escape without changing its value and restores keyboard focus', async () => {
  mount();
  const sort = screen.getByRole('combobox');
  sort.focus();
  fireEvent.keyDown(sort, { key: 'ArrowDown' });
  await screen.findByRole('listbox');
  fireEvent.keyDown(sort, { key: 'Escape' });
  await waitFor(() => {
    expect(sort).toHaveAttribute('aria-expanded', 'false');
    expect(sort).toHaveFocus();
  });
  expect(sort).toHaveTextContent('com_knowledge.home_next.sort_create_time');
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
});

it.each(['name', 'update_time'])('restores %s and its card order after the home page remounts', async (sort) => {
  mockData.mine[0].updatedAt = '2026-03-01';
  const view = mount();
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
  fireEvent.click(await screen.findByRole('option', { name: `com_knowledge.home_next.sort_${sort}` }));
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_knowledge.home_next.created 1' }));
  expect(screen.getByRole('combobox')).toHaveTextContent(`com_knowledge.home_next.sort_${sort}`);
  view.unmount();

  mount();
  expect(screen.getByRole('combobox')).toHaveTextContent(`com_knowledge.home_next.sort_${sort}`);
  expect(screen.getAllByRole('article').map((card) => within(card).getByRole('heading').textContent))
    .toEqual(['Alpha', 'Beta', 'Department']);
});

it('supports arrow-key category selection and preserves focus', async () => {
  mount();
  const first = screen.getByRole('tab', { name: 'com_knowledge.home_next.all 3' });
  act(() => first.focus());
  fireEvent.keyDown(first, { key: 'ArrowRight' });
  await waitFor(() => {
    expect(screen.getByRole('tab', { name: 'com_knowledge.home_next.department 1' })).toHaveFocus();
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });
});

it('starts a name search in all spaces and keeps the keyword when narrowing by tab', async () => {
  mockData.joined[0].description = 'Alpha description';
  mockSearch.mockResolvedValueOnce({ rows: [{ ...mockData.mine[0], source: 'created' }] });
  const user = userEvent.setup();
  mount();
  const department = screen.getByRole('tab', { name: 'com_knowledge.home_next.department 1' });
  fireEvent.mouseDown(department);

  const searchName = 'com_knowledge.home_next.search_by_name';
  const trigger = screen.getByRole('button', { name: searchName });
  act(() => trigger.focus());
  expect(trigger).toHaveFocus();
  await user.keyboard('{Enter}');
  const search = screen.getByRole('textbox', { name: searchName });
  expect(search).toHaveFocus();
  expect(department).toHaveAttribute('aria-selected', 'true');
  fireEvent.change(search, { target: { value: '   ' } });
  expect(department).toHaveAttribute('aria-selected', 'true');

  fireEvent.change(search, { target: { value: '  LPHA  ' } });
  expect(await screen.findByRole('tab', { name: 'com_knowledge.home_next.all 1', selected: true })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Alpha' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Beta' })).not.toBeInTheDocument();

  await user.click(department);
  expect(search).toHaveValue('  LPHA  ');
  expect(await screen.findByRole('status')).toHaveTextContent('com_knowledge.no_matched_space');
  expect(screen.queryByRole('link', { name: 'Alpha' })).not.toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'com_ui_clear' }));
  expect(search).toHaveFocus();
  expect(search).toHaveValue('');
  expect(department).toHaveAccessibleName('com_knowledge.home_next.department 1');
  expect(department).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('link', { name: 'Department' })).toBeInTheDocument();
});

it('searches spaces beyond the first rendered batch', async () => {
  mockData.mine = Array.from({ length: 60 }, (_, index) => row(String(index + 1), `Space ${index + 1}`));
  mount();
  mockSearch.mockResolvedValueOnce({ rows: [{ ...mockData.mine[59], source: 'created' }] });
  expect(screen.queryByRole('link', { name: 'Space 60' })).not.toBeInTheDocument();

  const searchName = 'com_knowledge.home_next.search_by_name';
  await userEvent.click(screen.getByRole('button', { name: searchName }));
  fireEvent.change(screen.getByRole('textbox', { name: searchName }), { target: { value: 'Space 60' } });

  expect(await screen.findByRole('link', { name: 'Space 60' })).toBeInTheDocument();
  expect(screen.getAllByRole('article')).toHaveLength(1);
});

it('keeps full category counts and exposes later cards when tabbing through a large list', () => {
  mockData = {
    mine: Array.from({ length: 100 }, (_, index) => row(String(index + 1), `Space ${index + 1}`)),
    joined: [],
    department: [row('101', 'Department')],
  };
  mount();
  expect(screen.getByRole('tab', { name: 'com_knowledge.home_next.all 101', selected: true })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Space 25' })).not.toBeInTheDocument();

  const lastLink = screen.getByRole('link', { name: 'Space 24' });
  act(() => lastLink.focus());
  expect(lastLink).toHaveFocus();
  expect(screen.getByRole('link', { name: 'Space 25' })).toBeInTheDocument();

  fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_knowledge.home_next.department 1' }));
  expect(screen.getAllByRole('article')).toHaveLength(1);
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_knowledge.home_next.all 101' }));
  expect(screen.getByRole('link', { name: 'Space 24' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Space 25' })).not.toBeInTheDocument();
});

it('keeps latest pin first through sort changes, unpin and re-pin', async () => {
  mockPin.mockImplementation(async (id: string, isPinned: boolean) => {
    const update = (list: KnowledgeSpace[]) => list.map((space) => space.id === id ? { ...space, isPinned } : space);
    mockData = { mine: update(mockData.mine), joined: update(mockData.joined), department: update(mockData.department) };
  });
  mount();
  const cardNamed = (name: string) => screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name }))!;
  const order = () => screen.getAllByRole('article').map((node) => within(node).getByRole('heading').textContent);
  fireEvent.click(within(cardNamed('Beta')).getByRole('button', { name: 'com_knowledge.pin_space' }));
  await waitFor(() => expect(within(cardNamed('Beta')).getByRole('button', { name: 'com_knowledge.unpin' })).toBeEnabled());
  fireEvent.click(within(cardNamed('Alpha')).getByRole('button', { name: 'com_knowledge.pin_space' }));
  await waitFor(() => expect(within(cardNamed('Alpha')).getByRole('button', { name: 'com_knowledge.unpin' })).toBeEnabled());
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
  fireEvent.click(await screen.findByRole('option', { name: 'com_knowledge.home_next.sort_name' }));
  expect(order()).toEqual(['Alpha', 'Beta', 'Department']);
  fireEvent.click(within(cardNamed('Beta')).getByRole('button', { name: 'com_knowledge.unpin' }));
  await waitFor(() => expect(order()).toEqual(['Alpha', 'Beta', 'Department']));
  fireEvent.click(within(cardNamed('Beta')).getByRole('button', { name: 'com_knowledge.pin_space' }));
  await waitFor(() => expect(within(cardNamed('Beta')).getByRole('button', { name: 'com_knowledge.unpin' })).toBeEnabled());
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
  fireEvent.click(await screen.findByRole('option', { name: 'com_knowledge.home_next.sort_create_time' }));
  expect(order()).toEqual(['Beta', 'Alpha', 'Department']);
});

it('hides count badges during loading or failure and exposes retry', () => {
  mockLoading = true;
  const view = mount();
  expect(screen.getByRole('tab', { selected: true })).toHaveAccessibleName('com_knowledge.home_next.all');
  expect(screen.queryAllByRole('article')).toHaveLength(0);
  mockLoading = false; mockError = new Error('network');
  view.rerender(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><KnowledgeHomePage {...callbacks} /></QueryClientProvider></MemoryRouter>);
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.getByRole('tab', { selected: true })).toHaveAccessibleName('com_knowledge.home_next.all');
  fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
  expect(mockRetry).toHaveBeenCalledTimes(1);
});

it('keeps the home controls when all real lists are empty', () => {
  mockData = { mine: [], joined: [], department: [] };
  mount();
  expect(screen.getByRole('tab', { selected: true })).toHaveAccessibleName('com_knowledge.home_next.all');
  expect(screen.getByRole('status')).toHaveTextContent('com_knowledge.home_next.empty_all');
  expect(screen.getByRole('button', { name: 'com_knowledge.create_knowledge_space' })).toBeEnabled();
});

it.each([
  ['created', 'mine', 'Create a space', 'Nothing here yet. Create a space', 'onCreateSpace'],
  ['joined', 'joined', 'Go to the square', 'Nothing here yet. Go to the square to explore', 'onKnowledgeSquare'],
] as const)('offers the next action when the %s tab is empty', async (category, list, label, message, action) => {
  mockData[list] = [];
  const i18n = createInstance();
  await i18n.init({ lng: 'en', resources: { en: { translation } } });
  render(<I18nextProvider i18n={i18n}><MemoryRouter><QueryClientProvider client={new QueryClient()}>
    <KnowledgeHomePage {...callbacks} category={category} />
  </QueryClientProvider></MemoryRouter></I18nextProvider>);

  const status = screen.getByRole('status');
  expect(status).toHaveTextContent(message);
  expect(screen.getByRole('tabpanel').querySelector('svg')).toBeInTheDocument();
  await userEvent.click(within(status).getByRole('button', { name: label }));
  expect(callbacks[action]).toHaveBeenCalledTimes(1);
});

it('locks repeated pin operations and passes the original category from the all tab', async () => {
  let finish: () => void = () => undefined;
  mockPin.mockImplementation(() => new Promise<void>((resolve) => { finish = resolve; }));
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Department' }))!;
  const pin = within(card).getByRole('button', { name: 'com_knowledge.pin_space' });
  fireEvent.click(pin); fireEvent.click(pin);
  expect(mockPin).toHaveBeenCalledTimes(1);
  expect(mockPin).toHaveBeenCalledWith('3', true, 'department');
  expect(pin).toBeDisabled();
  await act(async () => { finish(); });
  expect(pin).toBeEnabled();
});

it('resolves permissions when opening the portaled menu and hides unauthorized edit/delete', async () => {
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Alpha' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  await waitFor(() => expect(screen.getByRole('menu')).toBeInTheDocument());
  expect(mockEnsurePermissions).toHaveBeenCalledWith('1');
  expect(screen.queryByRole('menuitem', { name: 'com_knowledge.space_settings' })).not.toBeInTheDocument();
  expect(screen.queryByRole('menuitem', { name: 'com_knowledge.delete_space' })).not.toBeInTheDocument();
});

it('hands destructive deletion to the confirmation owner only with the permission', async () => {
  mockPermissions = { '1': ['delete', 'edit'] };
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Alpha' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  const menu = await screen.findByRole('menu');
  await waitFor(() => expect(within(menu).getAllByRole('menuitem')).toHaveLength(2));
  expect(within(menu).queryByRole('menuitem', { name: 'com_knowledge.pin_space' })).not.toBeInTheDocument();
  const deleteAction = within(menu).getByRole('menuitem', { name: 'com_knowledge.delete_space' });
  expect(deleteAction).toHaveClass('text-danger');
  fireEvent.click(deleteAction);
  await waitFor(() => expect(mockDelete).toHaveBeenCalledWith('1'));
  expect(mockConfirm).not.toHaveBeenCalled();
});

it('keeps creation and discovery disabled until the plugin gate resolves', () => {
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><KnowledgeHomePage {...callbacks} enabled={false} /></QueryClientProvider></MemoryRouter>);
  expect(screen.getByRole('button', { name: 'com_knowledge.create_knowledge_space' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'com_knowledge.home_next.square' })).not.toBeInTheDocument();
});

it('shows a permission loading row instead of privileged actions', async () => {
  mockPermissionLoading = true;
  mount();
  const more = screen.getAllByRole('button', { name: 'com_knowledge.home_next.more' })[0];
  fireEvent.keyDown(more, { key: 'Enter' });
  expect(await screen.findByRole('menuitem', { name: 'com_knowledge.loading' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.queryByRole('menuitem', { name: 'com_knowledge.delete_space' })).not.toBeInTheDocument();
});

it('exposes permitted settings and confirmed exit in the joined-space menu', async () => {
  mockPermissions = { '2': ['edit', 'manage_permission'] };
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Beta' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  const menu = await screen.findByRole('menu');
  await waitFor(() => expect(within(menu).getAllByRole('menuitem')).toHaveLength(2));
  expect(within(menu).getByRole('menuitem', { name: 'com_knowledge.space_settings' })).not.toHaveAttribute('aria-disabled', 'true');
  expect(within(menu).queryByRole('menuitem', { name: 'com_knowledge.pin_space' })).not.toBeInTheDocument();
  expect(within(menu).getByRole('menuitem', { name: 'com_knowledge.space_settings' })).toBeInTheDocument();
  fireEvent.click(within(menu).getByRole('menuitem', { name: 'com_knowledge.exit_space_short' }));
  await waitFor(() => expect(mockLeave).toHaveBeenCalledWith('2'));
  expect(mockConfirm).toHaveBeenCalledWith(expect.objectContaining({ description: 'com_knowledge.confirm_exit_space' }));
});

it('unpins from the card button without entering the space', async () => {
  mockData.mine[0].isPinned = true;
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Alpha' }))!;
  const pin = within(card).getByRole('button', { name: 'com_knowledge.unpin' });
  expect(pin).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(pin);
  await waitFor(() => expect(mockPin).toHaveBeenCalledWith('1', false, 'created'));
  expect(callbacks.onSpaceSelect).not.toHaveBeenCalled();
});

it('loads the actual creator from detail only when the list omits it', async () => {
  mockData.mine[0].creatorId = '42';
  mockCreatorInfo.mockResolvedValue({ ...mockData.mine[0], creator: 'Actual creator' });
  mount();
  expect(await screen.findByText('Actual creator')).toBeInTheDocument();
  expect(screen.getByText('A')).toHaveClass('bg-fill-4', 'text-white');
  expect(mockCreatorInfo).toHaveBeenCalledWith('1');
});

it('uses the sidebar photo for the signed-in creator without assigning it to a namesake', () => {
  mockUser = { id: '42', username: 'jingyao', avatar: '/object/bucket/avatar/42/current.png' };
  Object.assign(mockData.mine[0], { creatorId: '42', creator: 'jingyao' });
  Object.assign(mockData.joined[0], { creatorId: '43', creator: 'jingyao' });
  Object.assign(mockData.department[0], { creatorId: '44', creator: 'Another creator', creatorAvatar: '/other.png' });
  mount();

  const own = screen.getByRole('link', { name: 'Alpha' });
  const namesake = screen.getByRole('link', { name: 'Beta' });
  const other = screen.getByRole('link', { name: 'Department' });
  const photo = own.querySelector('footer img');
  expect(photo).toHaveAttribute('src', mockUser.avatar);
  expect(within(namesake).getByText('J')).toHaveClass('bg-fill-4', 'text-white');
  expect(other.querySelector('footer img')).toHaveAttribute('src', '/other.png');
  expect(mockCreatorInfo).not.toHaveBeenCalled();

  fireEvent.error(photo!);
  expect(within(own).getByText('J')).toHaveClass('bg-fill-4', 'text-white');
});

it('updates the signed-in creator name and fallback on the current page when their nickname changes', () => {
  mockUser = { id: '42', username: 'Kinyoo', avatar: '' };
  Object.assign(mockData.mine[0], { creatorId: '42', creator: 'Kinyoo' });
  const view = mount();
  const card = within(screen.getByRole('link', { name: 'Alpha' }));
  expect(card.getByText('Kinyoo')).toBeInTheDocument();
  expect(card.getByText('K')).toHaveClass('bg-fill-4', 'text-white');

  mockUser = { ...mockUser, username: 'admin' };
  view.refresh();
  expect(card.getByText('admin')).toBeInTheDocument();
  expect(card.getByText('A')).toHaveClass('bg-fill-4', 'text-white');
  expect(card.queryByText('Kinyoo')).not.toBeInTheDocument();
  expect(mockCreatorInfo).not.toHaveBeenCalled();
});

it('opens existing space settings instead of renaming inline', async () => {
  mockPermissions = { '1': ['edit'] };
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Alpha' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: 'com_knowledge.space_settings' }));
  expect(callbacks.onSpaceSettings).toHaveBeenCalledWith(mockData.mine[0]);
  expect(callbacks.onSpaceSelect).not.toHaveBeenCalled();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(mockUpdate).not.toHaveBeenCalled();
});


it('does not leave when the exit confirmation is cancelled', async () => {
  mockConfirm.mockResolvedValue(false);
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Beta' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: 'com_knowledge.exit_space_short' }));
  await waitFor(() => expect(mockConfirm).toHaveBeenCalled());
  expect(mockLeave).not.toHaveBeenCalled();
});

it.each(['Alpha', 'Department'])('does not offer exit for %s', async (name) => {
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  const menu = await screen.findByRole('menu');
  expect(within(menu).queryByRole('menuitem', { name: 'com_knowledge.exit_space_short' })).not.toBeInTheDocument();
});

it('offers exit rather than deleting a joined space even with delete permission', async () => {
  mockPermissions = { '2': ['delete'] };
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Beta' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  const menu = await screen.findByRole('menu');
  expect(await within(menu).findByRole('menuitem', { name: 'com_knowledge.exit_space_short' })).toBeInTheDocument();
  expect(within(menu).queryByRole('menuitem', { name: 'com_knowledge.delete_space' })).not.toBeInTheDocument();
});

it.each(['organization_grant', 'creator', 'no_personal_grant'])('hides exit for a joined card denied by %s', async (reason) => {
  mockExitStatus.mockResolvedValue({ can_exit: false, reason });
  mockPermissions = { '2': ['delete'] };
  mount();
  expect(mockExitStatus).not.toHaveBeenCalled();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Beta' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  await waitFor(() => expect(mockExitStatus).toHaveBeenCalledWith('2'));
  await waitFor(() => expect(screen.queryByRole('menuitem', { name: 'com_knowledge.loading' })).not.toBeInTheDocument());
  expect(screen.queryByRole('menuitem', { name: 'com_knowledge.exit_space_short' })).not.toBeInTheDocument();
  expect(screen.queryByRole('menuitem', { name: 'com_knowledge.delete_space' })).not.toBeInTheDocument();
});

it('keeps exit hidden while the server status is unresolved', async () => {
  mockExitStatus.mockImplementation(() => new Promise(() => {}));
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Beta' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  expect(await screen.findByRole('menuitem', { name: 'com_knowledge.loading' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.queryByRole('menuitem', { name: 'com_knowledge.exit_space_short' })).not.toBeInTheDocument();
});

it('executes server-authorized personal exit independently of the department category', async () => {
  mockExitStatus.mockResolvedValue({ can_exit: true, reason: null });
  mount();
  const card = screen.getAllByRole('article').find((node) => within(node).queryByRole('link', { name: 'Department' }))!;
  fireEvent.keyDown(within(card).getByRole('button', { name: 'com_knowledge.home_next.more' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: 'com_knowledge.exit_space_short' }));
  await waitFor(() => expect(mockLeave).toHaveBeenCalledWith('3'));
});

it('defers later pages, shows full counts and searches across all groups', async () => {
  mockUsePages = true;
  mockPage.mockImplementation(async (section, _order, page) => {
    if (section !== 'joined') return { rows: [], total: 0 };
    if (page === 2) return { rows: [row('51', 'Last match', '2025-01-01')], total: 51 };
    return {
      rows: Array.from({ length: 50 }, (_, i) => row(String(i + 1), `Space ${i}`, i < 35 ? '2026-02-01' : '2026-01-01')),
      total: 51, next: 2,
    };
  });
  mount();
  await screen.findByRole('tab', { name: 'com_knowledge.home_next.all 51' });
  expect(screen.getAllByRole('article')).toHaveLength(24);
  expect(mockPage).toHaveBeenCalledTimes(3);
  expect(mockEnsurePermissions).not.toHaveBeenCalled();
  const name = 'com_knowledge.home_next.search_by_name';
  await userEvent.click(screen.getByRole('button', { name }));
  mockSearch.mockResolvedValueOnce({ rows: [{ ...row('51', 'Last match'), source: 'joined' }] });
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value: 'Last match' } });
  await screen.findByRole('link', { name: 'Last match' });
  expect(screen.getByRole('tab', { name: 'com_knowledge.home_next.all 1' })).toBeInTheDocument();
  expect(mockSearch).toHaveBeenCalledTimes(1);
  expect(mockPage).toHaveBeenCalledTimes(3);
});

it('finishes timestamp ties across pages before merging groups and removes duplicates', async () => {
  mockUsePages = true;
  mockPage.mockImplementation(async (section, _order, page) => {
    if (section === 'department') return { rows: [row('4', 'Old', '2025-01-01')], total: 1 };
    if (section === 'joined') return { rows: [row('2', 'Second')], total: 1 };
    if (page === 1) return { rows: [row('3', 'Third')], total: 2, next: 2 };
    return { rows: [row('3', 'Third'), row('1', 'First')], total: 2 };
  });
  mount();
  await screen.findByRole('link', { name: 'First' });
  expect(screen.getAllByRole('article').map((card) => within(card).getByRole('heading').textContent))
    .toEqual(['First', 'Second', 'Third', 'Old']);
  expect(mockPage).toHaveBeenCalledTimes(4);
});

it('preloads page two once near the grid end and stops at exactly 100 rows', async () => {
  mockUsePages = true;
  mockPage.mockImplementation(async (section, _order, page) => {
    if (section !== 'mine') return { rows: [], total: 0 };
    const rows = Array.from({ length: 50 }, (_, i) => {
      const id = (page - 1) * 50 + i + 1;
      return row(String(id), `Item ${id}`, new Date(1760000000000 - id * 1000).toISOString());
    });
    return { rows, total: 100, next: page === 1 ? 2 : undefined };
  });
  const original = window.IntersectionObserver;
  let enter!: () => void;
  window.IntersectionObserver = class {
    constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
      if (options?.rootMargin === '0px 0px 300px') {
        enter = () => callback([{ isIntersecting: true } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
      }
    }
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof IntersectionObserver;
  try {
    mount();
    await screen.findByRole('link', { name: 'Item 24' });
    expect(mockPage).toHaveBeenCalledTimes(3);
    act(() => { enter(); enter(); });
    await waitFor(() => expect(mockPage).toHaveBeenCalledWith('mine', 'create_time', 2));
    await screen.findByRole('link', { name: 'Item 48' });
    for (const id of [72, 96, 100]) {
      act(() => enter());
      await screen.findByRole('link', { name: `Item ${id}` });
    }
    expect(screen.getAllByRole('article')).toHaveLength(100);
    expect(mockPage).toHaveBeenCalledTimes(4);
  } finally {
    window.IntersectionObserver = original;
  }
});

it('waits for composition, cancels stale requests and continues past an empty page', async () => {
  mockSearch.mockImplementationOnce(() => new Promise(() => {}))
    .mockResolvedValueOnce({ rows: [], next: 'later' })
    .mockResolvedValueOnce({ rows: ['department', 'created', 'joined'].map((source, i) =>
      ({ ...row(String(i + 5), 'A%_B'), source })) });
  mount();
  const name = 'com_knowledge.home_next.search_by_name';
  await userEvent.click(screen.getByRole('button', { name }));
  const field = screen.getByRole('textbox', { name });
  fireEvent.compositionStart(field);
  fireEvent.change(field, { target: { value: 'draft' } });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 300)); });
  expect(mockSearch).not.toHaveBeenCalled();
  fireEvent.compositionEnd(field);
  fireEvent.keyDown(field, { key: 'Enter' });
  await waitFor(() => expect(mockSearch).toHaveBeenCalledTimes(1));
  fireEvent.change(field, { target: { value: '  a%_B  ' } });
  expect(screen.queryByText('com_knowledge.no_matched_space')).toBeNull();
  await screen.findByRole('tab', { name: 'com_knowledge.home_next.all 3' });
  expect(mockSearch.mock.calls[0][4].aborted).toBe(true);
  expect(mockSearch).toHaveBeenLastCalledWith('a%_b', 'all', 'create_time', 'later', expect.anything());
  for (const group of ['created', 'joined', 'department']) {
    expect(screen.getByRole('tab', { name: 'com_knowledge.home_next.' + group + ' 1' })).toBeInTheDocument();
  }
});

it('fetches the next search page only on advance, without partial totals or overlapping IDs', async () => {
  const rows = Array.from({ length: 50 }, (_, i) => ({ ...row(String(i + 1), 'Hit ' + (i + 1)), source: 'joined' }));
  mockSearch.mockResolvedValueOnce({ rows, next: 'next' })
    .mockResolvedValueOnce({ rows: [rows[49], { ...row('51', 'Hit 51'), source: 'joined' }] });
  mount();
  const name = 'com_knowledge.home_next.search_by_name';
  await userEvent.click(screen.getByRole('button', { name }));
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value: 'hit' } });
  const last = await screen.findByRole('link', { name: 'Hit 24' });
  expect(mockSearch).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('tab', { name: 'com_knowledge.home_next.all' })).toBeInTheDocument();
  act(() => last.focus());
  await screen.findByRole('tab', { name: 'com_knowledge.home_next.joined 51' });
  act(() => screen.getByRole('link', { name: 'Hit 48' }).focus());
  expect(screen.getAllByRole('article')).toHaveLength(51);
  expect(mockSearch).toHaveBeenCalledTimes(2);
});

it('appends name search pages in server order across groups and different collations', async () => {
  window.localStorage.setItem('knowledge-home-sort:test-user', 'name');
  const rows = Array.from({ length: 50 }, (_, i) => ({
    ...row(String(i + 10), 'Search Z0' + (i + 10)), source: ['joined', 'created', 'department'][i % 3],
  }));
  const tail = { ...row('60', 'Search apple'), source: 'department' };
  mockSearch.mockResolvedValueOnce({ rows, next: 'next' }).mockResolvedValueOnce({ rows: [rows[49], tail] });
  mount();
  const name = 'com_knowledge.home_next.search_by_name';
  await userEvent.click(screen.getByRole('button', { name }));
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value: 'Search' } });
  const last = await screen.findByRole('link', { name: rows[23].name });
  expect(mockSearch).toHaveBeenCalledWith('search', 'all', 'name', undefined, expect.anything());
  act(() => last.focus());
  await screen.findByRole('tab', { name: 'com_knowledge.home_next.all 51' });
  act(() => screen.getByRole('link', { name: rows[47].name }).focus());
  const links = screen.getAllByRole('link', { name: /^Search / });
  expect(links).toHaveLength(51);
  [...rows, tail].forEach((item, index) => expect(links[index]).toHaveAccessibleName(item.name));
});

it('retries a failed search and never interprets an error as no results', async () => {
  mockSearch.mockRejectedValueOnce(new Error('failed'));
  mount();
  const name = 'com_knowledge.home_next.search_by_name';
  await userEvent.click(screen.getByRole('button', { name }));
  fireEvent.change(screen.getByRole('textbox', { name }), { target: { value: 'former' } });
  const retry = await screen.findByRole('button', { name: 'com_ui_retry' });
  expect(screen.queryByText('com_knowledge.no_matched_space')).toBeNull();
  fireEvent.click(retry);
  await screen.findByText('com_knowledge.no_matched_space');
  expect(mockSearch).toHaveBeenCalledTimes(2);
});
