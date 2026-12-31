import type { ReactNode } from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import i18n, { resources } from '~/locales/i18n';
import { CapabilityCenterPage } from './CapabilityCenterPage';
import type { Capability } from '~/api/capabilities';

const companyKey = 'tianyancha_get_company_baseinfo';
const english = resources.en.tool.tools[companyKey];
const chinese = resources['zh-Hans'].tool.tools[companyKey];
const provider = Object.entries(resources.en.tool.categories).find(([, value]) => value.name === 'Tianyancha')?.[0] ?? '';
const mockCompany: Capability = {
  id: 'tool:42', resource_id: 42, kind: 'builtin', tool_key: companyKey,
  name: chinese.name, description: chinese.desc, provider, ready: true,
  availability_enabled: true, demo: false, trial: null, invocation_name: 'mcp__bisheng__bisheng_tool_42',
};
let mockCatalog: { items: Capability[]; usage_modes_migrating: boolean } = { items: [mockCompany], usage_modes_migrating: false };
let mockUser: { role: string; plugins?: unknown };
beforeEach(() => {
  mockCatalog = { items: [mockCompany], usage_modes_migrating: false };
  mockUser = { role: 'user' };
});

jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { id: 'test-user', ...mockUser } }),
  useLocalize: () => (key: string, options: object) => jest.requireActual('~/locales/i18n').default.t(key, options),
}));
jest.mock('@tanstack/react-query', () => ({
  useQuery: (key: string[]) => ({ data: key[1] === 'scope' ? 'test-scope' : key[0] === 'skill-center' ? undefined : mockCatalog }),
  useQueryClient: () => ({ invalidateQueries: jest.fn(), cancelQueries: jest.fn(), getQueryData: jest.fn(), setQueryData: jest.fn() }),
  useMutation: () => ({ reset: jest.fn(), mutate: jest.fn() }),
}));
jest.mock('~/api/capabilities', () => ({ getCapabilities: jest.fn(), setCapabilityAvailability: jest.fn(), runCapabilityTrial: jest.fn() }));
jest.mock('~/api/skillCenter', () => ({ getSkillScope: jest.fn() }));
jest.mock('~/pages/skills/SkillCenterPane', () => ({ SkillCenterPane: () => null }));
jest.mock('~/pages/skills/SkillList', () => ({ SkillListSkeleton: () => null }));
jest.mock('~/types/chat', () => ({ QueryKeys: { bishengConfig: 'config' } }));
jest.mock('~/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }));
jest.mock('bisheng-icons', () => ({ Outlined: { Skill: () => null, Plus: () => null } }));
jest.mock('lucide-react', () => ({ Wrench: () => null, CheckCircle2: () => null, Play: () => null }));
jest.mock('~/components/ModuleHome', () => ({
  MODULE_HOME_COLUMN: '', MODULE_HOME_FRAME: '',
  ModuleHomeHeader: ({ title, children }: { title: string; children: ReactNode }) => <header>{title}{children}</header>,
}));
// Keep the page and detail renderers real; layout primitives are lightweight test surfaces.
jest.mock('@bisheng/ui', () => ({
  Button: ({ children, onClick }: { children: ReactNode; onClick: () => void }) => <button onClick={onClick}>{children}</button>,
  SearchInput: ({ value, onChange, ...props }: { value: string; onChange: (event: unknown) => void; 'aria-label': string }) =>
    <input aria-label={props['aria-label']} value={value} onChange={onChange} />,
  StateView: ({ title }: { title: string }) => <p>{title}</p>,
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

test('English search, list and selected details use the same existing tool translation', () => {
  render(<Page />);
  const search = screen.getByRole('textbox');
  for (const query of ['Company basic', 'legal rep.', 'Tianyancha', chinese.name]) {
    fireEvent.change(search, { target: { value: query } });
    expect(screen.getByRole('button', { name: english.name })).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('button', { name: english.name }));
  const detail = within(screen.getByRole('dialog'));
  expect(detail.getByRole('heading', { name: english.name })).toBeInTheDocument();
  expect(detail.getByText(english.desc)).toBeInTheDocument();
  expect(detail.getByText(/Tianyancha/)).toBeInTheDocument();
});

test('an open detail and its list follow a language change together', async () => {
  const page = render(<Page />);
  fireEvent.click(screen.getByRole('button', { name: english.name }));
  await act(async () => { await i18n.changeLanguage('zh-Hans'); });
  page.rerender(<Page />);
  expect(screen.getByRole('button', { name: chinese.name })).toBeInTheDocument();
  expect(within(screen.getByRole('dialog')).getByRole('heading', { name: chinese.name })).toBeInTheDocument();
  expect(within(screen.getByRole('dialog')).getByText(chinese.desc)).toBeInTheDocument();
});

test('keeps the entered search when changing capability categories', () => {
  render(<Page />);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Company basic' } });
  fireEvent.click(screen.getByRole('button', { name: i18n.t('com_capability_center.all') }));
  expect(screen.getByRole('textbox')).toHaveValue('Company basic');
  fireEvent.click(screen.getByRole('button', { name: i18n.t('com_capability_center.tool') }));
  expect(screen.getByRole('button', { name: english.name })).toBeInTheDocument();
  expect(screen.getByRole('textbox')).toHaveValue('Company basic');
});

test('tool row and detail switches share one label; a non-boolean state renders no switch (AC-19)', () => {
  mockCatalog = { usage_modes_migrating: false, items: [mockCompany, { ...mockCompany, id: 'tool:43', resource_id: 43, tool_key: null, name: 'Unmanaged', availability_enabled: null }] };
  render(<Page />);
  const label = i18n.t('com_capability_center.allow_in_chat');
  expect(screen.getByRole('switch', { name: `${label}: ${english.name}` })).toBeInTheDocument();
  expect(screen.getAllByRole('switch')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: english.name }));
  expect(within(screen.getByRole('dialog')).getByRole('switch', { name: label })).toBeInTheDocument();
  expect(within(screen.getByRole('dialog')).getByText(label)).toBeInTheDocument();
});

test('"On by default" shows only for a default tool the user has not touched (AC-17)', () => {
  mockCatalog = { usage_modes_migrating: false, items: [
    { ...mockCompany, usage_mode: 'default', availability_explicit: false },
    { ...mockCompany, id: 'tool:44', resource_id: 44, tool_key: null, name: 'Touched', usage_mode: 'default', availability_explicit: true, availability_enabled: false },
    { ...mockCompany, id: 'tool:45', resource_id: 45, tool_key: null, name: 'Opt-in', usage_mode: 'optional', availability_explicit: false, availability_enabled: false },
  ] };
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
  mockCatalog = { usage_modes_migrating: false, items: Array.from({ length: 250 }, (_, index) => ({
    ...mockCompany, id: `tool:${1000 + index}`, resource_id: 1000 + index, tool_key: null, name: `Tool ${index}`,
  })) };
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
