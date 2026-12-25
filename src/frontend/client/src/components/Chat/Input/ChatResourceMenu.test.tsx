beforeAll(() => { global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }; });
import { useState, type ReactNode } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ChatResourceMenu } from './ChatResourceMenu';
import { ChatSkillSelector } from './ChatSkillSelector';
import { useAgentToolPreferences } from './AgentToolSelector';
import { ComposerSubmenu } from './ComposerSubmenu';
import type { KnowledgeItem } from './knowledgeTypes';
import type { TaskModeSkill } from '~/store/linsight';

const { RecoilRoot } = jest.requireActual('recoil');
const originalResizeObserver = global.ResizeObserver;
beforeAll(() => {
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});
afterAll(() => { global.ResizeObserver = originalResizeObserver; });

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, useAuthContext: () => ({ user: { id: 'menu-test' } }), useScrollRevealRef: () => () => {} }));
beforeEach(() => localStorage.clear());
jest.mock('~/store', () => {
  const { atom } = jest.requireActual('recoil');
  return { __esModule: true, default: {
    selectedAgentTools: atom({ key: 'menu-tools', default: [] }),
  } };
});
const mockSpaces = [{ id: '1', name: 'Policy' }, { id: '2', name: 'Product' }];
const mockLoadMore = jest.fn();
let mockHasMore = false;
jest.mock('~/hooks/useVisibleKnowledgeSpaces', () => ({
  useVisibleKnowledgeSpaces: ({ keyword }: { keyword: string }) => ({
    spaces: mockSpaces.filter((space) => space.name.toLowerCase().includes(keyword.toLowerCase())),
    hasMore: mockHasMore, loadMore: mockLoadMore,
  }),
}));
beforeEach(() => {
  mockHasMore = false;
  mockLoadMore.mockClear();
});
const tools = [{ id: 1, name: 'Web search', default_checked: true, children: [{ id: 2, tool_key: 'web_search' }] }];
jest.mock('~/api/linsight', () => ({
  getSelectableSkills: async () => [
    { name: 'research', display_name: 'Research', description: 'Look up a topic' },
    { name: 'reports', display_name: 'Reports', description: 'Summarize records '.repeat(50).trim() },
    { name: 'drafts', display_name: 'Drafts', description: 'Recommended, not turned on', recommended: true, enabled: false },
  ],
  pickerSkills: jest.requireActual('~/api/linsight').pickerSkills,
}));

async function openMenu() {
  fireEvent.keyDown(screen.getByRole('button', { name: 'dshChat.addContext' }), { key: 'ArrowDown' });
  await screen.findByRole('menu');
}

async function openTools() {
  fireEvent.click(screen.getByRole('menuitem', { name: 'com_ui_tools' }));
  const search = await screen.findByRole('searchbox', { name: 'com_nav_tool_search' });
  expect(search).toHaveFocus();
  expect(screen.queryByRole('menuitem', { name: 'dshChat.backToCapabilities' })).toBeNull();
  expect(screen.queryByText('com_ui_tools')).toBeNull();
  return search;
}

async function reopenMenu() {
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  await openMenu();
}

test('add menu owns tool toggles and retains selection after reopening', async () => {
  const upload = jest.fn(); const research = jest.fn();
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={tools}
    showTools showResearch researchActive showFileUpload showKnowledgeSelection
    onFileUploadClick={upload} onResearchChange={research} /></RecoilRoot>);
  expect(screen.queryByRole('menuitemcheckbox')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Web search' })).toBeNull();
  await openMenu();
  await openTools();
  const search = screen.getByRole('menuitemcheckbox', { name: 'Web search' });
  expect(search).toHaveAttribute('aria-checked', 'false');
  fireEvent.click(search);
  expect(search).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(search);
  expect(search).toHaveAttribute('aria-checked', 'false');
  fireEvent.keyDown(search, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  expect(screen.queryByRole('button', { name: 'Web search' })).toBeNull();
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'false');
  await reopenMenu();
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'com_linsight_task_mode' }));
  expect(research).toHaveBeenCalledTimes(1);
  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'com_ui_upload_files' }));
  expect(upload).toHaveBeenCalledTimes(1);
});

test('the tools entry stays without turned-on tools and explains where to turn them on', async () => {
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={[]} showTools /></RecoilRoot>);
  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'com_ui_tools' }));
  expect(await screen.findByRole('status')).toHaveTextContent('dshChat.toolsEmpty');
  expect(screen.queryByRole('searchbox')).toBeNull();
  expect(screen.queryByRole('menuitemcheckbox', { name: 'shared:run_steps.web_search' })).toBeNull();
});

test('a long tool menu mounts only the rows in view and finds any row by search', async () => {
  const many = Array.from({ length: 150 }, (_, index) => ({ id: 100 + index, name: `Tool ${index}`, children: [{ id: 1000 + index, tool_key: `t${index}` }] }));
  const height = jest.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
    return this.classList.contains('dsh-command-picker-list') ? 340 : 0;
  });
  try {
    render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={many} showTools /></RecoilRoot>);
    await openMenu();
    const search = await openTools();
    const mounted = screen.getAllByRole('menuitemcheckbox').length;
    expect(mounted).toBeGreaterThan(0);
    expect(mounted).toBeLessThan(40);
    fireEvent.change(search, { target: { value: 'Tool 149' } });
    expect(screen.getByRole('menuitemcheckbox', { name: 'Tool 149' })).toBeInTheDocument();
  } finally { height.mockRestore(); }
});

test('offers only the unified knowledge-space picker', async () => {
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} showKnowledgeSelection /></RecoilRoot>);
  await openMenu();
  expect(screen.queryByRole('menuitem', { name: 'dshChat.selectKnowledgeBases' })).toBeNull();
  await openKnowledgePage();
});

async function openKnowledgePage() {
  fireEvent.click(screen.getByRole('menuitem', { name: 'dshChat.selectKnowledge' }));
  const search = await screen.findByRole('searchbox', { name: 'dshChat.searchKnowledge' });
  expect(search).toHaveFocus();
  expect(screen.getByRole('menu')).toContainElement(search);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('menuitem', { name: 'dshChat.backToCapabilities' })).toBeNull();
  expect(screen.queryByText('dshChat.selectKnowledge')).toBeNull();
  expect(screen.queryByText('dshChat.selectedKnowledge')).toBeNull();
  expect(screen.queryByRole('menuitem', { name: 'com_ui_cancel' })).toBeNull();
  expect(screen.queryByRole('menuitem', { name: 'dshChat.confirmKnowledge' })).toBeNull();
  return search;
}

function ControlledKnowledgeResources({ initialValue = [], onChange }: {
  initialValue?: KnowledgeItem[];
  onChange: (value: KnowledgeItem[]) => void;
}) {
  const [value, setValue] = useState(initialValue);
  return <RecoilRoot><ChatResourceMenu value={value} onChange={(next) => {
    setValue(next);
    onChange(next);
  }} showKnowledgeSelection /></RecoilRoot>;
}

describe.each(['browser', 'Desktop'])('%s knowledge picker', (host) => {
  const originalPresentation = window.dshChatPresentation;
  const reportKnowledgeDialog = jest.fn();

  beforeEach(() => {
    if (host === 'Desktop') {
      window.dshChatPresentation = { reportLanding: jest.fn(), reportKnowledgeDialog };
    } else {
      delete window.dshChatPresentation;
    }
    reportKnowledgeDialog.mockClear();
  });
  afterEach(() => {
    if (originalPresentation) window.dshChatPresentation = originalPresentation;
    else delete window.dshChatPresentation;
  });

  test('adds and removes knowledge in the open composer menu across searches', async () => {
    mockHasMore = true;
    const saved = { id: '1', name: 'Policy', type: 'space' as const };
    const org = { id: 'org', name: 'Enterprise', type: 'org' as const };
    const added = { id: '2', name: 'Product', type: 'space' as const };
    const onChange = jest.fn();
    render(<ControlledKnowledgeResources initialValue={[org, saved]} onChange={onChange} />);
    await openMenu();
    const search = await openKnowledgePage();

    fireEvent.keyDown(search, { key: 'ArrowDown' });
    const firstRow = screen.getByRole('menuitemcheckbox', { name: 'Policy' });
    expect(firstRow).toHaveFocus();
    fireEvent.keyDown(firstRow, { key: 'ArrowUp' });
    expect(search).toHaveFocus();
    const product = screen.getByRole('menuitemcheckbox', { name: 'Product' });
    fireEvent.click(product);
    expect(product).toBeChecked();
    expect(onChange).toHaveBeenNthCalledWith(1, [org, saved, added]);
    expect(screen.getByRole('menu')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'Policy' } });
    expect(screen.queryByRole('menuitemcheckbox', { name: 'Product' })).toBeNull();
    fireEvent.keyDown(firstRow, { key: ' ' });
    expect(firstRow).not.toBeChecked();
    expect(onChange).toHaveBeenNthCalledWith(2, [org, added]);
    fireEvent.click(screen.getByRole('menuitem', { name: 'dshChat.loadMoreKnowledge' }));
    expect(mockLoadMore).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenCalledTimes(2);
    expect(reportKnowledgeDialog).not.toHaveBeenCalled();
    expect(screen.getByRole('menu')).toContainElement(search);
  });

  test('Escape keeps applied knowledge and restores composer focus', async () => {
    const onChange = jest.fn();
    render(<ControlledKnowledgeResources onChange={onChange} />);
    await openMenu();
    const search = await openKnowledgePage();
    const policy = screen.getByRole('menuitemcheckbox', { name: 'Policy' });
    fireEvent.click(policy);
    expect(policy).toBeChecked();
    expect(onChange).toHaveBeenCalledWith([{ id: '1', name: 'Policy', type: 'space' }]);

    fireEvent.keyDown(search, { key: 'Escape', isComposing: true });
    expect(screen.getByRole('menu')).toBeInTheDocument();
    fireEvent.keyDown(search, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
    expect(screen.getByRole('button', { name: 'dshChat.addContext' })).toHaveFocus();

    await openMenu();
    await openKnowledgePage();
    expect(screen.getByRole('menuitemcheckbox', { name: 'Policy' })).toBeChecked();
    expect(onChange).toHaveBeenCalledTimes(1);
  });
});

function SelectedCapabilities() {
  const [research, setResearch] = useState(false);
  return <ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={tools} showTools showResearch
    researchActive={research} onResearchChange={() => setResearch((active) => !active)} />;
}

test('selected tools stay in the menu while task mode keeps its own control', async () => {
  render(<RecoilRoot><SelectedCapabilities /></RecoilRoot>);
  await openMenu();
  await openTools();
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Web search' }));
  await reopenMenu();
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'com_linsight_task_mode' }));
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  expect(screen.queryByRole('button', { name: 'Web search' })).toBeNull();
  expect(screen.getByRole('button', { name: 'com_linsight_task_mode' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'com_linsight_task_mode' }));
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Web search' }));
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'false');
});

test('panel follows composer width after resizing and positions above attached resources', async () => {
  let width = 720;
  const originalObserver = global.ResizeObserver;
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  const bounds = jest.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return (this.classList.contains('dsh-chat-composer')
      ? { width, height: 180, top: 300, left: 100, bottom: 480, right: 100 + width }
      : { width: 28, height: 28, top: 440, left: 112, bottom: 468, right: 140 }) as DOMRect;
  });
  const view = render(<RecoilRoot><div className="dsh-chat-composer"><ChatResourceMenu
    value={[]} onChange={jest.fn()} showFileUpload /></div></RecoilRoot>);
  try {
    await openMenu();
    expect(screen.getByRole('menu')).toHaveStyle({ width: '720px' });
    width = 480;
    fireEvent(window, new Event('resize'));
    expect(screen.getByRole('menu')).toHaveStyle({ width: '480px' });
  } finally { view.unmount(); bounds.mockRestore(); global.ResizeObserver = originalObserver; }
});

test('selected platform tools keep their checkbox without a toolbar tag', async () => {
  const configured = [{ id: 3, name: 'Calculator', children: [{ id: 4, tool_key: 'calculator' }] }];
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={configured} showTools /></RecoilRoot>);
  await openMenu();
  await openTools();
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Calculator' }));
  fireEvent.keyDown(screen.getByRole('menuitemcheckbox', { name: 'Calculator' }), { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
  expect(screen.queryByRole('button', { name: 'Calculator' })).toBeNull();
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Calculator' })).toHaveAttribute('aria-checked', 'true');
});

test('tool search filters by name and description without changing the selected tools', async () => {
  const configured = [
    ...tools,
    { id: 3, name: 'Calculator', description: 'Arithmetic operations '.repeat(50).trim(), children: [{ id: 4, tool_key: 'calculator' }] },
  ];
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={configured} showTools /></RecoilRoot>);
  await openMenu();
  const search = await openTools();
  fireEvent.change(search, { target: { value: 'ARITHMETIC' } });
  const calculator = screen.getByRole('menuitemcheckbox', { name: 'Calculator' });
  const calculatorName = within(calculator).getByText('Calculator');
  expect(calculatorName.parentElement).not.toBe(calculator);
  expect(calculatorName.parentElement).toContainElement(within(calculator).getByText(/^Arithmetic operations/));
  expect(screen.queryByRole('menuitemcheckbox', { name: 'Web search' })).toBeNull();
  fireEvent.keyDown(search, { key: 'ArrowDown' });
  expect(calculator).toHaveFocus();
  fireEvent.click(calculator);
  expect(calculator).toBeChecked();
  expect(screen.getByRole('menu')).toContainElement(search);

  fireEvent.change(search, { target: { value: 'Web search' } });
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).not.toBeChecked();
  expect(screen.queryByRole('menuitemcheckbox', { name: 'Calculator' })).toBeNull();
  fireEvent.change(search, { target: { value: '' } });
  expect(screen.getByRole('menuitemcheckbox', { name: 'Calculator' })).toBeChecked();
});

test('skills open a search-first list and keep selected rows after Escape and reopening', async () => {
  function SkillResources() {
    const [selected, setSelected] = useState<TaskModeSkill[]>([]);
    return <ChatResourceMenu value={[]} onChange={jest.fn()} showFileUpload>
      <ChatSkillSelector selected={selected} disabled={false} onChange={setSelected} />
    </ChatResourceMenu>;
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={queryClient}><RecoilRoot><SkillResources /></RecoilRoot></QueryClientProvider>);
  await openMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'com_linsight_add_skill' }));
  expect(screen.queryByRole('menuitem', { name: 'com_ui_upload_files' })).toBeNull();
  expect(screen.queryByRole('menuitem', { name: 'dshChat.backToCapabilities' })).toBeNull();
  expect(screen.queryByText('com_linsight_add_skill')).toBeNull();
  const search = screen.getByRole('searchbox', { name: 'com_linsight_skill_search' });
  expect(search).toHaveFocus();
  await screen.findByRole('menuitemcheckbox', { name: /Research/ });
  expect(screen.queryByRole('menuitemcheckbox', { name: /Drafts/ })).toBeNull();
  fireEvent.change(search, { target: { value: 'reports' } });
  expect(screen.queryByRole('menuitemcheckbox', { name: /Research/ })).toBeNull();
  const reports = screen.getByRole('menuitemcheckbox', { name: /Reports/ });
  const reportName = within(reports).getByText('Reports');
  expect(reportName.parentElement).not.toBe(reports);
  expect(reportName.parentElement).toContainElement(within(reports).getByText(/^Summarize records/));
  fireEvent.keyDown(search, { key: 'ArrowDown' });
  expect(reports).toHaveFocus();
  fireEvent.click(reports);
  expect(reports).toBeChecked();
  expect(screen.getByRole('menu')).toContainElement(search);

  await reopenMenu();
  expect(screen.queryByRole('searchbox')).toBeNull();
  expect(screen.getByRole('menuitem', { name: 'com_ui_upload_files' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('menuitem', { name: 'com_linsight_add_skill' }));
  expect(screen.getByRole('searchbox')).toHaveValue('');
  expect(await screen.findByRole('menuitemcheckbox', { name: /Reports/ })).toBeChecked();
});


test('root starts with task mode and keeps skills and tools in separate second-level menus', async () => {
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={tools}
    showTools showResearch showFileUpload showKnowledgeSelection>
    <ComposerSubmenu label="Skills" icon={<span />}><input type="search" data-composer-picker-search aria-label="Search skills" /></ComposerSubmenu>
  </ChatResourceMenu></RecoilRoot>);
  await openMenu();
  expect(screen.getAllByRole('menuitemcheckbox').map(row => row.getAttribute('aria-label'))).toEqual(['com_linsight_task_mode']);
  expect(screen.getByRole('menu').querySelector('[role^="menuitem"]')).toHaveAttribute('aria-label', 'com_linsight_task_mode');
  expect(screen.queryByRole('menuitemcheckbox', { name: 'Web search' })).toBeNull();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toBeInTheDocument();
  expect(screen.queryByRole('menuitem', { name: 'Skills' })).toBeNull();
  await reopenMenu();
  fireEvent.click(screen.getByRole('menuitem', { name: 'Skills' }));
  expect(screen.getByRole('searchbox', { name: 'Search skills' })).toHaveFocus();
  expect(screen.queryByRole('menuitemcheckbox', { name: 'Web search' })).toBeNull();
});

function PreferencesOwner({ children }: { children: ReactNode }) {
  useAgentToolPreferences(tools);
  return <>{children}</>;
}

test('user tool choices survive page remounts with executable metadata and an explicit off state', async () => {
  localStorage.setItem('bs:menu-test:selectedAgentTools', '[]');
  const props = { value: [], onChange: jest.fn(), availableTools: tools, showTools: true };
  let view = render(<RecoilRoot><PreferencesOwner><ChatResourceMenu {...props} /></PreferencesOwner></RecoilRoot>);
  await openMenu();
  await openTools();
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Web search' }));
  await waitFor(() => expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)[0].children).toEqual([
    { id: 2, tool_key: 'web_search' },
  ]));
  view.unmount();
  view = render(<RecoilRoot><PreferencesOwner><ChatResourceMenu value={[]} onChange={jest.fn()} showFileUpload /></PreferencesOwner></RecoilRoot>);
  await waitFor(() => expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)).toHaveLength(1));
  view.unmount();
  view = render(<RecoilRoot><PreferencesOwner><ChatResourceMenu {...props} /></PreferencesOwner></RecoilRoot>);
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Web search' }));
  await waitFor(() => expect(localStorage.getItem('bs:menu-test:selectedAgentTools')).toBe('[]'));
  view.unmount();
  render(<RecoilRoot><PreferencesOwner><ChatResourceMenu {...props} /></PreferencesOwner></RecoilRoot>);
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'false');
});

test('account-disabled search is unavailable to select until the account enables it', async () => {
  const closed = [{ ...tools[0], children: [{ ...tools[0].children[0], enabled: false }] }];
  const props = { value: [], onChange: jest.fn(), showTools: true };
  const view = render(<RecoilRoot><ChatResourceMenu {...props} availableTools={closed} /></RecoilRoot>);
  await openMenu();
  await openTools();
  const row = screen.getByRole('menuitemcheckbox', { name: 'Web search' });
  expect(row).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(row);
  expect(row).toHaveAttribute('aria-checked', 'false');
  view.rerender(<RecoilRoot><ChatResourceMenu {...props} availableTools={tools} /></RecoilRoot>);
  const enabled = screen.getByRole('menuitemcheckbox', { name: 'Web search' });
  expect(enabled).not.toHaveAttribute('aria-disabled', 'true');
  expect(enabled).toHaveAttribute('aria-checked', 'false');
  fireEvent.click(enabled);
  expect(enabled).toHaveAttribute('aria-checked', 'true');
});

function DefaultPreferences({ availableTools }: { availableTools?: typeof tools }) {
  useAgentToolPreferences(availableTools);
  return <ChatResourceMenu value={[]} onChange={jest.fn()} availableTools={availableTools} showTools />;
}

test('admin defaults apply after loading without overwriting an explicit empty choice', async () => {
  const defaults = [{ ...tools[0], default_checked: true }];
  const view = render(<RecoilRoot><DefaultPreferences /></RecoilRoot>);
  expect(localStorage.getItem('bs:menu-test:selectedAgentTools')).toBeNull();
  view.rerender(<RecoilRoot><DefaultPreferences availableTools={defaults} /></RecoilRoot>);
  await waitFor(() => expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)).toHaveLength(1));
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Web search' }));
  await waitFor(() => expect(localStorage.getItem('bs:menu-test:selectedAgentTools')).toBe('[]'));
  view.unmount();
  render(<RecoilRoot><DefaultPreferences availableTools={defaults} /></RecoilRoot>);
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Web search' })).toHaveAttribute('aria-checked', 'false');
});

test('an empty catalog clears the selection, a loading one keeps it', async () => {
  localStorage.setItem('bs:menu-test:selectedAgentTools', JSON.stringify([{ id: 1, name: 'Web search', children: [{ id: 2, tool_key: 'web_search' }] }]));
  localStorage.setItem('bs:menu-test:agentToolDefaultsApplied', '[1]');
  const view = render(<RecoilRoot><DefaultPreferences availableTools={tools} /></RecoilRoot>);
  await waitFor(() => expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)).toHaveLength(1));
  view.rerender(<RecoilRoot><DefaultPreferences /></RecoilRoot>);
  expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)).toHaveLength(1);
  view.rerender(<RecoilRoot><DefaultPreferences availableTools={[]} /></RecoilRoot>);
  await waitFor(() => expect(localStorage.getItem('bs:menu-test:selectedAgentTools')).toBe('[]'));
});

test('a group that becomes a default mid-session is preselected on the next catalog change', async () => {
  const plain = [{ ...tools[0], default_checked: false }];
  localStorage.setItem('bs:menu-test:agentToolDefaultsApplied', '[]');
  const view = render(<RecoilRoot><DefaultPreferences availableTools={plain} /></RecoilRoot>);
  await waitFor(() => expect(localStorage.getItem('bs:menu-test:selectedAgentTools')).toBe('[]'));
  view.rerender(<RecoilRoot><DefaultPreferences availableTools={[{ ...tools[0], default_checked: true }]} /></RecoilRoot>);
  await waitFor(() => expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)).toHaveLength(1));
});

test('saved choices drop children removed from the configured tool group', async () => {
  localStorage.setItem('bs:menu-test:selectedAgentTools', JSON.stringify([
    { ...tools[0], children: [{ id: 2, tool_key: 'web_search' }, { id: 999, tool_key: 'removed' }] },
  ]));
  render(<RecoilRoot><DefaultPreferences availableTools={tools} /></RecoilRoot>);
  await waitFor(() => expect(JSON.parse(localStorage.getItem('bs:menu-test:selectedAgentTools')!)[0].children).toEqual([
    { id: 2, tool_key: 'web_search' },
  ]));
});

test.each(['dalle_image_generator', 'image_generation'])('image tool %s uses the shared display name', async (toolKey) => {
  const imageTools = [{ id: 4, name: 'Dalle3 drawing', is_preset: 1,
    children: [{ id: 4, tool_key: toolKey }] }];
  render(<RecoilRoot><ChatResourceMenu value={[]} onChange={jest.fn()}
    availableTools={imageTools} showTools /></RecoilRoot>);
  await openMenu();
  await openTools();
  expect(screen.getByRole('menuitemcheckbox', { name: 'tool:tools.image_generation.name' })).toBeInTheDocument();
  expect(screen.queryByText('Dalle3 drawing')).toBeNull();
});

// F004 design §7 item 7: uploading is off while a run is in progress.
test('disabled upload rows say why, and only while they are disabled', async () => {
  const upload = jest.fn(); const folder = jest.fn();
  const props = { value: [], onChange: jest.fn(), showFileUpload: true, onFileUploadClick: upload, onFolderUploadClick: folder };
  const view = render(<RecoilRoot><ChatResourceMenu {...props} fileUploadDisabled fileUploadDisabledReason="wait for the answer" /></RecoilRoot>);
  await openMenu();
  const files = screen.getByRole('menuitem', { name: 'com_ui_upload_files' });
  expect(files).toHaveAttribute('aria-disabled', 'true');
  expect(files).toHaveTextContent('wait for the answer');
  expect(files).not.toHaveTextContent('dshChat.uploadDescription');
  const folders = screen.getByText('com_ui_upload_folder').closest('[role="menuitem"]')!;
  expect(folders).toHaveAttribute('aria-disabled', 'true');
  expect(folders).toHaveTextContent('wait for the answer');
  fireEvent.click(files);
  fireEvent.click(folders);
  expect(upload).not.toHaveBeenCalled();
  expect(folder).not.toHaveBeenCalled();
  // The reason is tied to the disabled state: enabled rows keep their own description.
  view.rerender(<RecoilRoot><ChatResourceMenu {...props} fileUploadDisabledReason="wait for the answer" /></RecoilRoot>);
  const enabled = screen.getByRole('menuitem', { name: 'com_ui_upload_files' });
  expect(enabled).not.toHaveAttribute('aria-disabled');
  expect(enabled).toHaveTextContent('dshChat.uploadDescription');
  expect(screen.queryByText('wait for the answer')).toBeNull();
});
