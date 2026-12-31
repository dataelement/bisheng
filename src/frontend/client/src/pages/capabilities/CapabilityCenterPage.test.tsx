import type { ReactNode } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import i18n, { resources } from '~/locales/i18n';
import { CapabilityCenterPage } from './CapabilityCenterPage';
import type { ToolGroup } from '~/api/capabilities';

const companyKey = 'tianyancha_get_company_baseinfo';
const holdersKey = 'tianyancha_company_holders';
const english = resources.en.tool.tools[companyKey];
const holders = resources.en.tool.tools[holdersKey];
const chinese = resources['zh-Hans'].tool.tools[companyKey];
const category = Object.entries(resources.en.tool.categories).find(([, value]) => value.name === 'Tianyancha')?.[0] as keyof typeof resources.en.tool.categories;
const groupCopy = resources.en.tool.categories[category];
const groupChinese = resources['zh-Hans'].tool.categories[category];
const mockCompany: ToolGroup = {
  id: 'tool-group:7', resource_id: 7, kind: 'builtin', name: category, description: groupChinese.desc,
  availability_enabled: true, availability_explicit: true, usage_mode: 'optional',
  tools: [
    { id: 71, tool_key: companyKey, name: chinese.name, description: chinese.desc, opened: true, demo: false, trial: null },
    { id: 72, tool_key: holdersKey, name: 'holders', description: 'holders', opened: true, demo: false, trial: null },
  ],
};
const mcp = (resource_id: number, name: string, extra: Partial<ToolGroup> = {}): ToolGroup => ({
  ...mockCompany, id: `tool-group:${resource_id}`, resource_id, kind: 'mcp', name, description: 'Customers',
  tools: [{ ...mockCompany.tools[0], id: resource_id * 10, tool_key: null, name: `${name} lookup`, description: '' }], ...extra,
});
let mockCatalog: { items: ToolGroup[]; usage_modes_migrating: boolean } = { items: [mockCompany], usage_modes_migrating: false };
let mockSkillCenter: { platform: { data?: object[] }; personal: { data?: object[] } };
const mockSave = jest.fn();
let mockUser: { role: string; plugins?: unknown };
beforeEach(() => {
  mockCatalog = { items: [mockCompany], usage_modes_migrating: false };
  mockUser = { role: 'user' };
  mockSkillCenter = { platform: {}, personal: {} };
  mockSave.mockReset();
});

jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { id: 'test-user', ...mockUser } }),
  useLocalize: () => (key: string, options: object) => jest.requireActual('~/locales/i18n').default.t(key, options),
}));
jest.mock('@tanstack/react-query', () => ({
  useQuery: (key: string[]) => ({ data: key[1] === 'scope' ? 'test-scope' : key[0] === 'skill-center' ? undefined : mockCatalog }),
  useQueryClient: () => ({ invalidateQueries: jest.fn(), cancelQueries: jest.fn(), getQueryData: jest.fn(), setQueryData: jest.fn() }),
  useMutation: ({ mutationFn }: { mutationFn: (input: object) => Promise<void> }) => ({ mutateAsync: mutationFn }),
}));
jest.mock('~/api/capabilities', () => ({ getCapabilities: jest.fn(), setToolGroupAvailability: (...args: unknown[]) => mockSave(...args), runCapabilityTrial: jest.fn() }));
jest.mock('~/api/skillCenter', () => ({ getSkillScope: jest.fn() }));
jest.mock('~/components/Skills/useSkillCenter', () => ({ useSkillCenter: () => ({
  ...mockSkillCenter, canUpload: Array.isArray(mockUser.plugins) && mockUser.plugins.includes('upload_personal_skill'),
}) }));
jest.mock('~/components/Skills/localization', () => ({ matchesSkillSearch: (skill: { name: string }, keyword: string) => skill.name.includes(keyword) }));
jest.mock('~/pages/skills/SkillCenterPane', () => ({
  SkillCenterPane: ({ onShowAllSkills }: { onShowAllSkills?: () => void }) => <button onClick={onShowAllSkills}>skill pane</button>,
}));
jest.mock('~/pages/skills/SkillList', () => ({
  SkillListSkeleton: () => null,
  SkillGroup: ({ title, count, children }: { title: string; count: number; children: ReactNode }) => <section><h2>{`${title} · ${count}`}</h2>{children}</section>,
}));
jest.mock('~/types/chat', () => ({ QueryKeys: { bishengConfig: 'config' } }));
jest.mock('~/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }));
jest.mock('bisheng-icons', () => ({ Outlined: new Proxy({}, { get: () => () => null }) }));
jest.mock('lucide-react', () => new Proxy({}, { get: (_, key) => (key === '__esModule' ? false : () => null) }));
jest.mock('~/components/ModuleHome', () => ({
  MODULE_HOME_COLUMN: '', MODULE_HOME_FRAME: '',
  ModuleHomeHeader: ({ title, children }: { title: string; children: ReactNode }) => <header>{title}{children}</header>,
}));
// Keep the page and detail renderers real; layout primitives are lightweight test surfaces.
jest.mock('@bisheng/ui', () => ({
  Button: ({ children, onClick }: { children: ReactNode; onClick: () => void }) => <button onClick={onClick}>{children}</button>,
  SearchInput: ({ value, onChange, ...props }: { value: string; onChange: (event: unknown) => void; 'aria-label': string }) =>
    <input aria-label={props['aria-label']} value={value} onChange={onChange} />,
  StateView: ({ title, action }: { title: string; action?: ReactNode }) => <div><p>{title}</p>{action}</div>,
  Switch: ({ checked, onCheckedChange, 'aria-label': label }: { checked: boolean; onCheckedChange: (value: boolean) => void; 'aria-label': string }) =>
    <button role="switch" aria-checked={checked} aria-label={label} onClick={() => onCheckedChange(!checked)} />,
  Tag: ({ children }: { children: ReactNode }) => <span>{children}</span>,
  Input: () => null,
  Tabs: ({ items, onChange }: { items: { key: string; label: string }[]; onChange: (key: string) => void }) => <div>{items.map(item => <button key={item.key} onClick={() => onChange(item.key)}>{item.label}</button>)}</div>,
}));
jest.mock('~/components/ui/Dialog', () => ({
  Dialog: ({ children }: { children: ReactNode }) => <div role="dialog">{children}</div>,
  DialogContent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  DialogTitle: ({ children }: { children: ReactNode }) => <h2>{children}</h2>,
  DialogDescription: ({ children }: { children: ReactNode }) => <p>{children}</p>,
}));

function Page({ type = 'tool' }: { type?: string }) {
  return <MemoryRouter initialEntries={[`/?type=${type}`]}><CapabilityCenterPage /></MemoryRouter>;
}

beforeEach(async () => { await i18n.changeLanguage('en'); });

test.each(['all', 'skill'])('the %s tab requires an explicit upload grant in the login menu, even for admins', type => {
  const page = render(<Page type={type} />);
  const upload = { name: i18n.t('com_skill_center_upload') };
  expect(screen.queryByRole('button', upload)).not.toBeInTheDocument();
  for (const plugins of ['upload_personal_skill', [], ['home', 'linsight_task_mode']]) {
    mockUser.plugins = plugins;
    page.rerender(<Page type={type} />);
    expect(screen.queryByRole('button', upload)).not.toBeInTheDocument();
  }
  mockUser.plugins = ['home', 'upload_personal_skill'];
  page.rerender(<Page type={type} />);
  expect(screen.getByRole('button', upload)).toBeEnabled();
  mockUser = { role: 'admin', plugins: [] };
  page.rerender(<Page type={type} />);
  expect(screen.queryByRole('button', upload)).not.toBeInTheDocument();
  mockUser.plugins = ['upload_personal_skill'];
  page.rerender(<Page type={type} />);
  expect(screen.getByRole('button', upload)).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: i18n.t('com_capability_center.tool') }));
  expect(screen.queryByRole('button', upload)).not.toBeInTheDocument();
});

const label = () => i18n.t('com_capability_center.allow_in_chat');
const search = (value: string) => fireEvent.change(screen.getByRole('textbox'), { target: { value } });

test('a group is one row; its tools appear only in the details, without switches (F030 AC-01, AC-09)', () => {
  render(<Page />);
  expect(screen.getAllByRole('switch')).toHaveLength(1);
  expect(screen.getByText(groupCopy.desc)).toBeInTheDocument();
  expect(screen.queryByText(english.name)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: groupCopy.name }));
  const detail = within(screen.getByRole('dialog'));
  expect(detail.getByRole('heading', { name: groupCopy.name })).toBeInTheDocument();
  for (const copy of [english, holders]) expect(detail.getByText(copy.name)).toBeInTheDocument();
  expect(detail.getByText(english.desc)).toBeInTheDocument();
  expect(detail.getAllByRole('switch')).toHaveLength(1);
  expect(detail.getByRole('switch', { name: label() })).toBeInTheDocument();
  expect(detail.queryByText(i18n.t('com_capability_center.not_opened'))).not.toBeInTheDocument();
});

test('closing the details returns focus to the row that opened them', async () => {
  render(<Page />);
  const row = screen.getByRole('button', { name: groupCopy.name });
  row.focus();
  fireEvent.click(row);
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: i18n.t('com_capability_center.close') }));
  await waitFor(() => expect(screen.getByRole('button', { name: groupCopy.name })).toHaveFocus());
});

test('a search that only matches a tool says which one (F030 AC-07)', () => {
  render(<Page />);
  search(holders.name);
  expect(screen.getByRole('button', { name: groupCopy.name })).toBeInTheDocument();
  expect(screen.getByText(i18n.t('com_capability_center.includes', { names: holders.name }))).toBeInTheDocument();
  search(groupCopy.name);
  expect(screen.getByText(groupCopy.desc)).toBeInTheDocument();
  search('nothing like this');
  expect(screen.getByText(i18n.t('com_capability_center.no_results'))).toBeInTheDocument();
});

test('a group without a description lists its tools; one with a single tool has no list (F030 AC-02, AC-09)', () => {
  mockCatalog.items = [{ ...mcp(31, 'CRM', { description: '' }), tools: [
    { ...mockCompany.tools[0], id: 1, tool_key: null, name: 'find' }, { ...mockCompany.tools[0], id: 2, tool_key: null, name: 'update' },
  ] }, mcp(32, 'Orders')];
  render(<Page />);
  expect(screen.getByText('find, update')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Orders' }));
  expect(within(screen.getByRole('dialog')).queryByText(i18n.t('com_capability_center.included_tools'))).not.toBeInTheDocument();
});

test('the row and detail switches save the whole group (F030 AC-11)', async () => {
  mockSave.mockResolvedValue(undefined);
  render(<Page />);
  await act(async () => { fireEvent.click(screen.getByRole('switch', { name: `${label()}: ${groupCopy.name}` })); });
  expect(mockSave).toHaveBeenLastCalledWith(7, false);
  fireEvent.click(screen.getByRole('button', { name: groupCopy.name }));
  await act(async () => { fireEvent.click(within(screen.getByRole('dialog')).getByRole('switch', { name: label() })); });
  expect(mockSave).toHaveBeenCalledTimes(2);
});

test('a failed save is reported (F030 AC-19)', async () => {
  mockSave.mockRejectedValue(new Error('rejected'));
  render(<Page />);
  await act(async () => { fireEvent.click(screen.getByRole('switch')); });
  expect(screen.getByRole('alert')).toHaveTextContent(i18n.t('com_capability_center.availability_failed'));
});

test('a partly opened group is on and marks the tool that is still closed (F030 AC-14, AC-15)', () => {
  mockCatalog.items = [{ ...mockCompany, tools: [mockCompany.tools[0], { ...mockCompany.tools[1], opened: false }] }];
  render(<Page />);
  expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByRole('button', { name: groupCopy.name }));
  const detail = within(screen.getByRole('dialog'));
  expect(detail.getAllByText(i18n.t('com_capability_center.not_opened'))).toHaveLength(1);
  expect(detail.getByText(i18n.t('com_capability_center.partly_opened_hint'))).toBeInTheDocument();
});

test('a trial sits under its own tool and stays off with it (F030 AC-10)', () => {
  const trial = { scenario: 'order' as const, arguments: { order_id: 'DEMO-1' } };
  mockCatalog.items = [mcp(33, 'Demo', { tools: [{ ...mockCompany.tools[0], id: 5, tool_key: null, name: 'Orders', trial, demo: true }] })];
  render(<Page />);
  fireEvent.click(screen.getByRole('button', { name: 'Demo' }));
  expect(within(screen.getByRole('dialog')).getByRole('button', { name: i18n.t('com_capability_center.run') })).toBeInTheDocument();
});

test('an open detail and its list follow a language change together', async () => {
  const page = render(<Page />);
  fireEvent.click(screen.getByRole('button', { name: groupCopy.name }));
  await act(async () => { await i18n.changeLanguage('zh-Hans'); });
  page.rerender(<Page />);
  expect(screen.getByRole('button', { name: groupChinese.name })).toBeInTheDocument();
  expect(within(screen.getByRole('dialog')).getByText(chinese.name)).toBeInTheDocument();
});

test('the overview titles the tools section, opens all skills, and leaves out what does not match (F030 AC-04, AC-05, AC-06)', () => {
  mockSkillCenter = { platform: { data: [{ name: 'report' }] }, personal: { data: [] } };
  render(<Page type="all" />);
  const title = (count: number) => `${i18n.t('com_capability_center.tool')} · ${count}`;
  expect(screen.getByRole('heading', { level: 2, name: title(1) })).toBeInTheDocument();
  search('report');
  expect(screen.queryByRole('heading', { level: 2 })).not.toBeInTheDocument();
  expect(screen.queryByText(i18n.t('com_capability_center.no_results'))).not.toBeInTheDocument();
  search('nothing like this');
  expect(screen.getAllByText(i18n.t('com_capability_center.no_results'))).toHaveLength(1);
  expect(screen.queryByText('skill pane')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: i18n.t('com_skill_center_clear') }));
  fireEvent.click(screen.getByRole('button', { name: 'skill pane' }));
  expect(screen.getByText(i18n.t('com_capability_center.caption_skill'))).toBeInTheDocument();
});

test('keeps the entered search when changing capability categories', () => {
  render(<Page />);
  search('Tianyancha');
  fireEvent.click(screen.getByRole('button', { name: i18n.t('com_capability_center.all') }));
  expect(screen.getByRole('textbox')).toHaveValue('Tianyancha');
  fireEvent.click(screen.getByRole('button', { name: i18n.t('com_capability_center.tool') }));
  expect(screen.getByRole('button', { name: groupCopy.name })).toBeInTheDocument();
});

test('"On by default" shows only for a default group the user has not touched (AC-17)', () => {
  mockCatalog.items = [
    { ...mockCompany, usage_mode: 'default', availability_explicit: false },
    mcp(44, 'Touched', { usage_mode: 'default', availability_enabled: false }),
    mcp(45, 'Opt-in', { availability_explicit: false, availability_enabled: false }),
  ];
  render(<Page />);
  expect(screen.getAllByText(i18n.t('com_capability_center.default_on'))).toHaveLength(1);
  expect(screen.getByRole('heading', { name: 'Touched' })).toHaveClass('text-text-3');
});

test.each(['all', 'tool', 'skill'])('the %s tab explains what the switch does (AC-20)', (type) => {
  render(<Page type={type} />);
  expect(screen.getByText(i18n.t(`com_capability_center.caption_${type}` as 'com_capability_center.caption_all'))).toBeInTheDocument();
});

test('the tool caption names the tools that run only when selected', () => {
  expect(resources.en.translation.com_capability_center.caption_tool).toContain('Web search and the code executor are used only when you select them');
});

test('an unfinished upgrade migration is announced', () => {
  mockCatalog = { ...mockCatalog, usage_modes_migrating: true };
  render(<Page />);
  expect(screen.getByRole('status')).toHaveTextContent(i18n.t('com_capability_center.migrating'));
});

test('a long tool list mounts only the rows in view (AC-32)', () => {
  mockCatalog = { usage_modes_migrating: false, items: Array.from({ length: 250 }, (_, index) => mcp(1000 + index, `Tool ${index}`)) };
  const height = jest.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.tagName === 'MAIN' ? 650 : 0;
  });
  try {
    render(<Page />);
    const mounted = screen.getAllByRole('switch').length;
    expect(mounted).toBeGreaterThan(0);
    expect(mounted).toBeLessThan(60);
  } finally { height.mockRestore(); }
});
