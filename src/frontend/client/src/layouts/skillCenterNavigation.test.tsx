import { act, fireEvent, render, screen } from '@testing-library/react';
import { AliveScope } from 'react-activation';
import { Link, MemoryRouter, Route, Routes, useSearchParams } from 'react-router-dom';
import MainLayout from './MainLayout';
import { lastSectionPaths } from './appModuleNavPaths';

let mockPlugins = ['home', 'knowledge_space'];
let mockApproval = false;
const mockMenuNames = { home: 'Home', knowledge: 'Knowledge', channel: 'Subscriptions', apps: 'Apps' };
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { plugins: mockPlugins, menu_approval_mode_workbench: mockApproval }, isUserLoading: false, logout: jest.fn() }),
  useLocalize: () => (key: string) => key,
  useWorkbenchMenuNames: () => mockMenuNames,
  usePrefersMobileLayout: () => false,
  useScrollRevealRef: () => undefined,
}));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetBsConfig: () => ({ data: {} }) }));
jest.mock('~/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }));
jest.mock('~/utils/platformAccess', () => ({ canOpenWorkbench: () => true, canShowPlatformAdminEntry: () => false }));
jest.mock('bisheng-icons', () => {
  const icons = new Proxy({}, { get: () => () => null });
  return { Outlined: icons, Filled: icons, Colored: icons };
});
jest.mock('~/api/apps', () => ({ getBysConfigApi: () => Promise.resolve({ data: {} }) }));
jest.mock('~/store', () => ({ __esModule: true, default: { lang: 'zh-Hans', mobileSystemMenuOpenState: false } }));
jest.mock('~/pages/appChat/store/atoms', () => ({ bishengConfState: {} }));
jest.mock('recoil', () => ({ useRecoilState: (value: unknown) => jest.requireActual('react').useState(value) }));
jest.mock('./UserPopMenu', () => ({ UserPopMenu: () => null }));
jest.mock('~/components/Chat/Input/AgentToolSelector', () => ({
  useAgentToolPreferences: () => undefined, useDailySkillPreferences: () => undefined,
}));
jest.mock('~/pages/square/useSquareTypes', () => ({ useSquareTypes: () => [] }));
// Conversations and projects have their own suites; keep only the real navigation entries.
jest.mock('./WorkbenchSidebar', () => {
  const { Link: MockLink } = jest.requireActual('react-router-dom');
  const { useSidebarEntries } = jest.requireActual('./WorkbenchSidebar/useSidebarEntries');
  const { useWorkbenchNavLinks } = jest.requireActual('./useWorkbenchNavLinks');
  return {
    WorkbenchSidebar: () => {
      const home = useWorkbenchNavLinks().links.find((link: { section: string }) => link.section === 'home');
      return <nav>
        {home && <MockLink to={home.to}>{home.label}</MockLink>}
        {useSidebarEntries().map((entry: { id: string; to: string; label: string }) => (
          <MockLink key={entry.id} to={entry.to}>{entry.label}</MockLink>
        ))}
      </nav>;
    },
  };
});
jest.mock('./DesktopShellBridge', () => ({ DesktopShellBridge: () => null }));
jest.mock('./WorkbenchAccessGuard', () => () => null);
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => null }));
jest.mock('~/components/ui/Dialog', () => ({
  Dialog: () => null, DialogContent: () => null, DialogFooter: () => null,
  DialogHeader: () => null, DialogTitle: () => null,
}));

function RouteDrivenSkillDetails() {
  const [params, setParams] = useSearchParams();
  return <>
    <button onClick={() => setParams({ type: 'skill', skill: 'platform:xlsx' })}>Open Excel details</button>
    <button onClick={() => setParams({ type: 'skill', skill: 'platform:pptx' })}>Open PPT details</button>
    {params.get('skill') && <div role="dialog" aria-label={params.get('skill')!}>
      <button onClick={() => setParams({ type: 'skill' })}>Close details</button>
    </div>}
  </>;
}
function openRoute(path = '/capabilities?type=skill') {
  render(<MemoryRouter initialEntries={[path]}><AliveScope>
    <Link to="/c/new">Go to conversation</Link><Link to="/capabilities?type=skill">Return to skills</Link>
    <Routes><Route path="/" element={<MainLayout />}>
      <Route path="capabilities" element={<RouteDrivenSkillDetails />} />
      <Route path="c/new" element={<div>Conversation</div>} />
    </Route></Routes>
  </AliveScope></MemoryRouter>);
}
beforeEach(() => {
  mockPlugins = ['home', 'knowledge_space'];
  mockApproval = false;
  for (const key of Object.keys(lastSectionPaths)) delete lastSectionPaths[key];
});

it('places the capability center below Apps', async () => {
  mockPlugins = ['home', 'knowledge_space', 'subscription', 'apps'];
  openRoute('/c/new');
  await screen.findByText('Conversation');
  const names = screen.getAllByRole('link').map((link) => link.textContent ?? '');
  expect(names).toContain('Apps');
  expect(names.indexOf('com_capability_center.title')).toBeGreaterThan(names.indexOf('Apps'));
});
it('opens the capability center from the sidebar while preserving the last chat destination', async () => {
  lastSectionPaths.home = '/c/existing-chat';
  openRoute();
  expect(await screen.findByRole('link', { name: 'com_capability_center.title' })).toHaveAttribute('href', '/capabilities');
  expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute('href', '/c/existing-chat');
});
it('respects the home menu permission', async () => {
  mockPlugins = ['knowledge_space'];
  openRoute('/c/new');
  await screen.findByText('Conversation');
  expect(screen.getByRole('link', { name: 'Knowledge' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'com_capability_center.title' })).not.toBeInTheDocument();
});
it('keeps only the approval placeholder of Home while its access is pending', async () => {
  mockPlugins = ['knowledge_space'];
  mockApproval = true;
  openRoute('/c/new');
  expect(await screen.findByRole('link', { name: 'Home' })).toHaveAttribute('href', '/menu-unavailable?plugin=home');
  expect(screen.queryByRole('link', { name: 'com_capability_center.title' })).not.toBeInTheDocument();
});
it('opens and closes details after returning from a frozen conversation cache', async () => {
  openRoute();
  fireEvent.click(await screen.findByRole('button', { name: 'Open Excel details' }));
  expect(await screen.findByRole('dialog', { name: 'platform:xlsx' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close details' }));
  fireEvent.click(screen.getByRole('link', { name: 'Go to conversation' }));
  expect(await screen.findByText('Conversation')).toBeVisible();
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1100)); });
  fireEvent.click(screen.getByRole('link', { name: 'Return to skills' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Open PPT details' }));
  expect(await screen.findByRole('dialog', { name: 'platform:pptx' })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close details' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});
