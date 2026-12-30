import { refreshClientEnvironment } from "~/utils/clientEnvironment";
let mockTokenEnabled = false;
let mockDesktop = { enabled: false, isLoading: false };
jest.mock("~/hooks/useVersionManagementEnabled", () => ({
  usePersonalTokenEnabled: () => mockTokenEnabled,
}));
jest.mock("~/hooks/useDshDesktop", () => ({
  useDshDesktop: () => mockDesktop,
}));
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Outlet, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import SettingsPage from "./SettingsPage";
import { SettingsRoute } from "~/routes/SettingsRoute";
import { Suspense } from "react";

let mockMobile = false;
let mockHostHeader = false;
beforeEach(() => { mockMobile = false; mockHostHeader = false; });
jest.mock("~/hooks/useClientEnvironment", () => ({
  ...jest.requireActual("~/hooks/useClientEnvironment"),
  useClientEnvironment: () => ({
    channel: "web",
    capabilities: { hasHostChatHeader: mockHostHeader },
  }),
}));

const mockRefreshCount = jest.fn().mockResolvedValue(undefined);

jest.mock("recoil", () => ({
  ...jest.requireActual("recoil"),
  useSetRecoilState: () => jest.fn(),
}));

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  usePrefersMobileLayout: () => mockMobile,
}));

jest.mock("~/hooks/useNotificationCount", () => ({
  useNotificationCount: () => ({
    pendingApprovalCount: 0,
    refreshCount: mockRefreshCount,
    unreadCount: 0,
  }),
}));

jest.mock("~/components/approval/ApprovalPane", () => ({
  ApprovalPane: () => <div>approval-pane</div>,
}));

jest.mock("~/components/messageApproval/NotificationPane", () => ({
  NotificationPane: () => <div>notification-pane</div>,
}));

jest.mock("~/components/Settings/sections/GeneralSection", () => ({
  GeneralSection: () => <div>general-section</div>,
}));

jest.mock("./sections/AccountPane", () => ({
  AccountPane: () => <div>account-pane</div>,
}));
jest.mock("./sections/DesktopSettingsPane", () => ({
  DesktopSettingsPane: ({ section, onCountsChanged }: { section: string; onCountsChanged: () => void }) => (
    <main data-testid="desktop-content"><button onClick={onCountsChanged}>{section}</button></main>
  ),
}));

afterEach(() => {
  mockTokenEnabled = false;
  mockDesktop = { enabled: false, isLoading: false };
  delete window.dshChatPresentation;
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/");
});

function LocationProbe() {
  const location = useLocation();
  return (
    <div data-testid="location">{`${location.pathname}${location.search}${location.hash}`}</div>
  );
}

it.each([true, false])("keeps visible navigation stable while optional entries resolve (enabled=%s)", (enabled) => {
  const page = (envLoading: boolean) => (
    <MemoryRouter initialEntries={["/settings/general"]}>
      <Routes>
        <Route element={<Outlet context={{ envLoading }} />}>
          <Route path="/settings/:section" element={<SettingsPage />} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
  const { rerender } = render(page(true));
  const account = screen.getByTestId("settings-nav-account");
  const content = screen.getByText("general-section");
  expect(screen.queryByTestId("settings-nav-general")).toBeNull();
  expect(screen.queryByTestId("settings-nav-notifications")).toBeNull();

  mockTokenEnabled = enabled;
  mockDesktop = { enabled: false, isLoading: true };
  rerender(page(false));
  expect(screen.queryByTestId("settings-nav-general")).toBeNull();
  expect(screen.queryByTestId("settings-nav-desktop")).toBeNull();

  mockDesktop = { enabled, isLoading: false };
  rerender(page(false));
  expect(screen.getByTestId("settings-nav-account")).toBe(account);
  expect(screen.getByText("general-section")).toBe(content);
  expect(Boolean(screen.queryByTestId("settings-nav-ai-access"))).toBe(enabled);
  expect(Boolean(screen.queryByTestId("settings-nav-desktop"))).toBe(enabled);
  expect(screen.getByTestId("settings-nav-general")).not.toBeNull();
  expect(screen.getByTestId("settings-nav-notifications")).not.toBeNull();
});

describe("SettingsPage history", () => {
  it("remounts the native pane on a same-path replacement", async () => {
    const path = "/settings/my-tasks?dshSettings=1";
    window.history.replaceState({}, "", `/workspace${path}&embed=dsh`);
    window.dshChatPresentation = { reportLanding: jest.fn() };
    refreshClientEnvironment();
    function Reopen() {
      const navigate = useNavigate();
      return <button onClick={() => navigate(path, { replace: true })}>reopen</button>;
    }
    render(
      <MemoryRouter initialEntries={[path]}>
        <Reopen />
        <Suspense fallback={null}>
          <Routes><Route path="settings/:section?" element={<SettingsRoute />} /></Routes>
        </Suspense>
      </MemoryRouter>,
    );
    const previous = await screen.findByTestId("desktop-content");
    fireEvent.click(screen.getByText("reopen"));
    expect(await screen.findByTestId("desktop-content")).not.toBe(previous);
  });
  it.each([false, true])(
    "uses content-only settings only with the native bridge (native=%s)",
    async (native) => {
      mockRefreshCount.mockClear();
      window.history.replaceState(
        {},
        "",
        "/workspace/settings/account?embed=dsh&dshSettings=1",
      );
      if (native) window.dshChatPresentation = { reportLanding: jest.fn() };
      refreshClientEnvironment();
      render(
        <MemoryRouter
          initialEntries={["/settings/account?embed=dsh&dshSettings=1"]}
        >
          <Routes>
            <Route path="settings/:section?" element={<Suspense fallback={null}><SettingsRoute /></Suspense>} />
          </Routes>
        </MemoryRouter>,
      );
      if (native) {
        expect((await screen.findByTestId("desktop-content")).textContent).toBe(
          "account",
        );
        expect(screen.queryByRole("navigation")).toBeNull();
        expect(mockRefreshCount).not.toHaveBeenCalled();
        fireEvent.click(screen.getByText("account"));
        expect(mockRefreshCount).toHaveBeenCalledTimes(1);
      } else {
        expect(await screen.findByRole("navigation")).toBeTruthy();
        expect(screen.getByText("account-pane")).toBeTruthy();
        expect(screen.queryByTestId("desktop-content")).toBeNull();
      }
    },
  );
  it("returns to the entry page after settings sidebar navigation", () => {
    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/settings/account",
            state: {
              settingsOrigin: {
                historyIndex: null,
                path: "/knowledge/space/42?tab=files#recent",
              },
            },
          },
        ]}
      >
        <Routes>
          <Route path="settings/:section?" element={<SettingsPage />} />
          <Route path="*" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(
      screen.getByRole("button", {
        name: "com_message_approval_notifications",
      }),
    );
    expect(screen.getByText("notification-pane")).not.toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "com_ui_go_back" }));
    expect(screen.getByTestId("location").textContent).toContain(
      "/knowledge/space/42?tab=files#recent",
    );
  });
});

it.each([false, true])("keeps settings entries usable with native header=%s", (native) => {
  mockMobile = true;
  mockHostHeader = native;
  render(
    <MemoryRouter initialEntries={["/settings"]}>
      <Routes>
        <Route path="settings/:section?" element={<SettingsPage />} />
      </Routes>
    </MemoryRouter>,
  );
  const menu = screen.queryByRole("button", { name: "com_nav_open_sidebar" });
  const title = screen.queryByText("com_nav_settings");
  if (native) {
    expect(menu).toBeNull();
    expect(title).toBeNull();
  } else {
    expect(menu).toBeVisible();
    expect(title).toBeVisible();
  }
  fireEvent.click(screen.getByRole("button", { name: "com_account_info_title" }));
  expect(screen.getByText("account-pane")).toBeVisible();
});
