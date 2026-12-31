import { NavigationContext } from './navigation/context';
import type { SidebarEntry } from './WorkbenchSidebar/useSidebarEntries';
import type { Navigation } from './navigation/layout';
import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { QueryKeys } from "~/types/chat";
import { DesktopShellBridge } from "./DesktopShellBridge";
let mockEntries: SidebarEntry[] = [
  {
    id: "knowledge",
    to: "/knowledge",
    label: "Knowledge",
    active: true,
    icon: null,
  },
];
jest.mock("~/hooks/useVersionManagementEnabled", () => ({
  usePersonalTokenEnabled: () => true,
}));
const mockReport = jest.fn();
let mockChannel: "desktop" | "web" = "desktop";
const mockBranding = {
  welcomeMessage: "Team workspace",
  assistantIcon: { enabled: true, image: "https://files.example/logo.svg" },
};
jest.mock("~/hooks/queries/data-provider", () => ({
  useGetBsConfig: () => ({ data: mockBranding }),
}));
jest.mock("~/hooks", () => ({ useLocalize: () => () => "Default welcome" }));
jest.mock("react-router-dom", () => ({
  useLocation: () => ({ pathname: "/knowledge", search: "" }),
}));
jest.mock("~/hooks/useClientEnvironment", () => ({
  useClientEnvironment: () => ({
    channel: mockChannel,
    capabilities: { hasNativePresentation: mockChannel === "desktop" },
  }),
}));
jest.mock("~/hooks/useChatProjects", () => ({ useDesktopProjectRefresh: () => {} }));
jest.mock("~/hooks/useProjectMigration", () => ({ useProjectMigration: () => {} }));
jest.mock("~/components/Chat/useDesktopNavigation", () => ({
  useDesktopNavigation: () => {},
}));
jest.mock("~/components/Chat/useDesktopAppearance", () => ({
  useDesktopAppearance: () => {},
}));
jest.mock("./useDesktopLocale", () => ({ useDesktopLocale: () => {} }));
jest.mock("./useWorkbenchNavLinks", () => ({
  useWorkbenchNavLinks: () => ({
    links: [{ section: "home", label: "Welcome" }],
  }),
}));
jest.mock("./WorkbenchSidebar/useSidebarEntries", () => ({
  useSidebarEntries: () => mockEntries,
  splitSidebarEntries: (entries: unknown[]) => ({ shown: entries.slice(0, 3) }),
}));
afterEach(() => {
  delete window.dshChatPresentation;
  mockChannel = "desktop";
});

function renderBridge(children?: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const content = () => (
    <QueryClientProvider client={client}><DesktopShellBridge />{children}</QueryClientProvider>
  );
  return { ...render(content()), content, client };
}

it("publishes only available entries and replaces them after grants change", () => {
  window.dshChatPresentation = {
    reportLanding: jest.fn(),
    reportNavigation: mockReport,
  };
  const view = renderBridge();
  expect(mockReport).toHaveBeenLastCalledWith({
    settings: { aiAccess: true },
    branding: mockBranding,
    homeLabel: "Welcome",
    path: "/knowledge",
    entries: [
      {
        id: "knowledge",
        path: "/knowledge",
        label: "Knowledge",
        active: true,
        primary: true,
      },
    ],
  });
  mockEntries = [];
  view.rerender(view.content());
  expect(mockReport).toHaveBeenLastCalledWith({
    settings: { aiAccess: true },
    branding: mockBranding,
    homeLabel: "Welcome",
    path: "/knowledge",
    entries: [],
  });
});

it("refreshes the signed-in profile in place when the Desktop host reports a change", async () => {
  const listeners = new Set<() => void>();
  window.dshChatPresentation = {
    onProfileChanged(listener) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
  };
  const readProfile = jest.fn().mockResolvedValueOnce("Kinyoo").mockResolvedValueOnce("admin");
  function Profile() {
    const { data } = useQuery([QueryKeys.user], readProfile, { staleTime: Infinity });
    return <output>{data}</output>;
  }
  const view = renderBridge(<Profile />);
  expect(await screen.findByText("Kinyoo")).toBeInTheDocument();
  expect(listeners.size).toBe(1);

  act(() => { listeners.forEach(listener => listener()); });
  expect(await screen.findByText("admin")).toBeInTheDocument();
  expect(readProfile).toHaveBeenCalledTimes(2);

  view.unmount();
  expect(listeners.size).toBe(0);
});

it("does not subscribe to the host profile signal on ordinary Web pages", () => {
  mockChannel = "web";
  const subscribe = jest.fn();
  window.dshChatPresentation = { onProfileChanged: subscribe };
  renderBridge();
  expect(subscribe).not.toHaveBeenCalled();
});

it('reports a V2 application and an independent request without leaking the hosted slug into either bridge', () => {
  window.dshChatPresentation = { reportNavigation: mockReport };
  const layout: Navigation = {
    tenant_id: 21, user_id: 3, revision: 'v1', web_menu: ['workstation'], menu_approval_mode_workbench: true,
    entries: [
      { id: '17', kind: 'hosted', label: 'Purchase', slug: 'private-route', group: 'sidebar', access: 'granted', icon: 'box' },
      { id: 'square', kind: 'builtin', label: 'Discover', group: 'more', access: 'apply', icon: '' },
    ],
  };
  mockEntries = layout.entries.map(source => ({
    id: source.id, source, label: source.label, icon: null, active: false, to: '/private-route',
  }));
  render(<QueryClientProvider client={new QueryClient()}>
    <NavigationContext.Provider value={{ layout, pending: new Set(['home','square']), save: jest.fn(), retryLayout: jest.fn(), changes: [] }}>
      <DesktopShellBridge />
    </NavigationContext.Provider>
  </QueryClientProvider>);
  expect(mockReport).toHaveBeenCalledWith(expect.objectContaining({
    entries: [],
    navigationV2: {
      version: 2, tenantId: '21', userId: '3', revision: 'v1', homeAccess: 'apply', homePending: true, state: 'ready', inlineEditor: 'groups',
      entries: [
        { id: '17', kind: 'hosted', label: 'Purchase', group: 'sidebar', access: 'granted', icon: 'box', active: false },
        { id: 'square', kind: 'builtin', label: 'Discover', group: 'more', access: 'apply', pending: true, icon: '', active: false },
      ],
    },
  }));
});

it('saves only current desktop entries and rejects stale, hidden or cross-account edits', async () => {
  const item = { id: 'buy', kind: 'hosted', label: 'Purchase', group: 'sidebar', access: 'granted', icon: '' } as const;
  const layout: Navigation = { tenant_id: 4, user_id: 6, revision: 'r1', entries: [item], web_menu: ['home'], menu_approval_mode_workbench: false };
  mockEntries = [{ id: 'hosted:buy', source: item, label: item.label, icon: null, active: false, to: '/navigation/hosted/buy' }];
  const save = jest.fn().mockResolvedValue(undefined);
  const provider = <QueryClientProvider client={new QueryClient()}>
    <NavigationContext.Provider value={{ layout, save, retryLayout: jest.fn(), changes: [] }}>
      <DesktopShellBridge />
    </NavigationContext.Provider>
  </QueryClientProvider>;
  const edit = (extra = {}) => {
    const detail = { tenantId: '4', userId: '6', revision: 'r1',
      edit: { action: 'move', key: 'hosted:buy', group: 'more', index: 0 }, result: undefined as Promise<boolean> | undefined, ...extra };
    window.dispatchEvent(new CustomEvent('dsh:edit-sidebar', { detail }));
    return detail.result;
  };
  const view = render(provider);
  for (const mismatch of [{ userId: '0' }, { tenantId: '8' }, { revision: 'old' },
    { edit: { action: 'move', key: 'hosted:missing', group: 'more', index: 0 } }, { edit: { action: 'move', key: 'hosted:buy', group: 'hidden', index: 0 } },
    { edit: { action: 'move', key: 'hosted:buy', group: 'more', index: 1 } }]) {
    expect(edit(mismatch)).toBeUndefined();
  }
  expect(save).not.toHaveBeenCalled();
  await expect(edit()).resolves.toBe(true);
  expect(save).toHaveBeenCalledWith([expect.objectContaining({ key: 'hosted:buy', group: 'more' })]);
  save.mockRejectedValueOnce(new Error('storage'));
  await expect(edit({ edit: { action: 'reset' } })).resolves.toBe(false);
  view.unmount();
  mockChannel = 'web';
  render(provider);
  expect(edit()).toBeUndefined();
});
