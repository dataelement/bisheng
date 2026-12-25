import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import AppRoot from "./AppRoot";

const mockNavigate = jest.fn();
const mockCreate = jest.fn();
const mockSwitch = jest.fn();
const mockSystemMenu = jest.fn();
const mockRows = jest.fn();
let mockMobile = false;
let mockCompact = true;
let mockNarrow = false;
let mockSidebarVisible = true;
let mockMerged = true;
let mockHostChatHeader = false;
let mockReturnTo = "/square?type=apps";
const mockHeader = {
  title: "New conversation",
  conversationId: "old",
  flowId: "assistant",
  flowType: 5,
  hideShare: true,
};

jest.mock("~/hooks/useClientEnvironment", () => ({
  useClientEnvironment: () => ({
    channel: mockMobile ? "web" : "desktop",
    capabilities: { hasHostChatHeader: mockHostChatHeader },
    layout: { isNarrowViewport: mockNarrow, isCompactViewport: mockCompact },
  }),
}));
jest.mock("react-router-dom", () => ({
  useLocation: () => ({
    pathname: "/app/old/assistant/5",
    search: "",
    state: { appSurfaceReturn: mockReturnTo },
  }),
  useNavigate: () => mockNavigate,
  useParams: () => ({ fid: "assistant", type: "5" }),
  Outlet: () => <div>Conversation content</div>,
}));
jest.mock("react-activation", () => ({ useUnactivate: () => undefined }));
jest.mock("recoil", () => ({
  useRecoilState: (key: string) => {
    const [value, setValue] = jest
      .requireActual("react")
      .useState(mockSidebarVisible);
    return key === "sidebar" ? [value, setValue] : [[], mockRows];
  },
  useRecoilValue: (key: string) =>
    key === "header"
      ? mockMerged
        ? mockHeader
        : null
      : key === "conversation"
        ? mockHeader
        : false,
  useSetRecoilState: () => mockSystemMenu,
}));
jest.mock("~/store", () => ({
  __esModule: true,
  default: {
    chatMobileNavHiddenState: "navHidden",
    chatMobileHeaderState: "header",
    mobileSystemMenuOpenState: "systemMenu",
    conversationByIndex: () => "conversation",
  },
}));
jest.mock("~/pages/appChat/store/appSidebarAtoms", () => ({
  appConversationsState: "rows",
  sidebarVisibleState: "sidebar",
}));
jest.mock("~/pages/appChat/store/atoms", () => ({ currentChatState: "chat" }));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ isAuthenticated: true }),
  useMediaQuery: (query: string) =>
    query === "(max-width: 767px)" ? mockNarrow : mockCompact,
  usePrefersMobileLayout: () => mockMobile,
  useNewConvo: () => ({ newConversation: jest.fn() }),
}));
jest.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ setQueryData: jest.fn() }),
}));
jest.mock("~/types/chat", () => ({
  QueryKeys: { messages: "messages" },
  Constants: { NEW_CONVO: "new" },
}));
jest.mock("~/utils", () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(" "),
  generateUUID: () => "fresh",
}));
jest.mock("~/components/Banners", () => ({ Banner: () => null }));
jest.mock("~/components/Nav", () => ({
  MobileNav: jest.requireActual("~/components/Nav/MobileNav").default,
}));
jest.mock("~/components/Nav/NavToggle", () => ({
  __esModule: true,
  default: ({ navVisible, onToggle }: { navVisible: boolean; onToggle: () => void }) => (
    <button id="toggle-left-nav" aria-expanded={navVisible} onClick={onToggle}>App history</button>
  ),
}));
jest.mock("~/components/Nav/MobileChatHistoryDropdown", () => ({
  MobileChatHistoryDropdown: () => null,
}));
jest.mock("~/components/Share/ShareChat", () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock("~/pages/appChat/SideNav", () => ({
  SideNav: ({ compactHeader, onOpenConversation }: { compactHeader: boolean; onOpenConversation?: () => void }) => (
    <div>
      {compactHeader ? "Compact sidebar" : "App sidebar"}
      <button onClick={onOpenConversation}>Start app chat</button>
    </div>
  ),
}));
jest.mock("~/pages/appChat/hooks/useAppSidebar", () => ({
  useAppSidebar: () => ({
    conversations: [{ id: "old", title: "Previous conversation" }],
    activeConversationId: "old",
    switchConversation: mockSwitch,
    createNewChat: mockCreate,
    shareApp: jest.fn(),
    fetchConversations: jest.fn(),
    currentApp: { name: "Acceptance assistant", description: "Description" },
  }),
}));
jest.mock("~/components/Avator", () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock("~/pages/appChat/components/AppSwitcherDropdown", () => ({
  AppSwitcherDropdown: () => null,
}));
jest.mock("~/pages/appChat/components/AppSidebarConvoItem", () => ({
  AppSidebarConvoItem: ({
    conv,
    onClick,
  }: {
    conv: { title: string };
    onClick: () => void;
  }) => <button onClick={onClick}>{conv.title}</button>,
}));
jest.mock("bisheng-icons", () => ({
  ...jest.requireActual("bisheng-icons"),
  Outlined: {
    ...jest.requireActual("bisheng-icons").Outlined,
    SidebarMenu: () => null,
    Plus: () => null,
    Down: () => null,
  },
}));

beforeEach(() => {
  mockMobile = false;
  mockCompact = true;
  mockNarrow = false;
  mockSidebarVisible = true;
  mockMerged = true;
  mockHostChatHeader = false;
  localStorage.clear();
  sessionStorage.clear();
  mockReturnTo = "/square?type=apps";
});

it.each([true, false])(
  "toggles the compact browser app sidebar from visibility %s",
  (visible) => {
    mockMobile = true;
    mockSidebarVisible = visible;
    render(<AppRoot />);
    const menu = screen.getByTestId("mobile-header-left-action");
    expect(menu).toHaveAttribute("aria-expanded", String(visible));
    fireEvent.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", String(!visible));
    fireEvent.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", String(visible));
    expect(mockSystemMenu).toHaveBeenCalledTimes(0);
  },
);

it.each([true, false])(
  "preserves app sidebar visibility %s when starting with plus",
  (visible) => {
    mockMobile = true;
    mockSidebarVisible = visible;
    render(<AppRoot />);
    fireEvent.click(screen.getByTestId("mobile-header-new-chat-button"));
    expect(screen.getByTestId("mobile-header-left-action")).toHaveAttribute(
      "aria-expanded",
      String(visible),
    );
    expect(screen.getByText("Compact sidebar").closest("#chat-history-nav")).toHaveClass(
      visible ? "w-[240px]" : "w-0",
    );
    expect(mockNavigate).toHaveBeenCalledWith("/app/fresh/assistant/5", {
      state: { appSurfaceReturn: "/square?type=apps" },
    });
    expect(mockRows).toHaveBeenCalledTimes(1);
  },
);

it("keeps the desktop app layout when the embed crosses 1024px", async () => {
  const view = render(<AppRoot />);
  expect(screen.getByText("App sidebar")).toBeVisible();
  expect(view.container.querySelector(".dsh-mobile-chat-header")).toBeNull();
  mockCompact = false;
  await act(async () => {
    view.rerender(<AppRoot />);
  });
  expect(screen.getByText("App sidebar")).toBeVisible();
  expect(view.container.querySelector(".dsh-mobile-chat-header")).toBeNull();
});

it("closes history and toggles the app sidebar with the menu button", () => {
  mockMobile = true;
  render(<AppRoot />);
  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  const menu = screen.getByTestId("mobile-header-left-action");
  expect(menu.className).not.toContain("pointer-events-none");
  fireEvent.click(menu);
  expect(screen.queryByRole("region")).toBeNull();
  expect(menu).toHaveAttribute("aria-expanded", "false");
});

it.each(["plus", "history"])(
  "closes history and preserves the sidebar when creating through %s",
  (entry) => {
    mockMobile = true;
    render(<AppRoot />);
    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    fireEvent.click(
      entry === "plus"
        ? screen.getByTestId("mobile-header-new-chat-button")
        : screen.getByRole("button", { name: "com_knowledge_start_new_chat" }),
    );
    expect(screen.queryByRole("region")).toBeNull();
    expect(screen.getByTestId("mobile-header-left-action")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    if (entry === "history") expect(mockCreate).toHaveBeenCalledTimes(1);
    else expect(mockNavigate).toHaveBeenCalledTimes(1);
  },
);

it("switches conversations and closes history", () => {
  mockMobile = true;
  render(<AppRoot />);
  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  fireEvent.click(
    screen.getByRole("button", { name: "Previous conversation" }),
  );
  expect(mockSwitch).toHaveBeenCalledWith({
    id: "old",
    title: "Previous conversation",
  });
  expect(screen.queryByRole("region")).toBeNull();
});

it("returns keyboard focus to the title on Escape and releases its listener", () => {
  mockMobile = true;
  const view = render(<AppRoot />);
  const title = screen.getByRole("button", { name: "New conversation" });
  title.focus();
  fireEvent.click(title);
  screen.getByRole("button", { name: "Previous conversation" }).focus();
  view.rerender(<AppRoot />);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("region")).toBeNull();
  expect(title).toHaveFocus();
  fireEvent.click(title);
  view.unmount();
  const escape = new KeyboardEvent("keydown", {
    key: "Escape",
    cancelable: true,
  });
  document.dispatchEvent(escape);
  expect(escape.defaultPrevented).toBe(false);
});

it("retains the mobile system menu destination", () => {
  mockMobile = true;
  mockNarrow = true;
  render(<AppRoot />);
  fireEvent.click(screen.getByTestId("mobile-header-left-action"));
  expect(mockSystemMenu).toHaveBeenCalledWith(true);
});

it("retains the app sidebar toggle before a conversation title is available", () => {
  mockMobile = true;
  mockMerged = false;
  render(<AppRoot />);
  const menu = screen.getByTestId("mobile-header-left-action");
  fireEvent.click(menu);
  expect(menu).toHaveAttribute("aria-expanded", "false");
});

// The compact header owns a visible return action throughout title hydration.
it.each([true, false])(
  "keeps return available as the title loads with sidebar=%s",
  (visible) => {
    mockMobile = true;
    mockSidebarVisible = visible;
    mockMerged = false;
    const view = render(<AppRoot />);
    expect(
      screen.getByRole("button", { name: "com_ui_go_back" }),
    ).toBeVisible();
    mockMerged = true;
    view.rerender(<AppRoot />);
    fireEvent.click(screen.getByRole("button", { name: "com_ui_go_back" }));
    expect(mockNavigate).toHaveBeenCalledWith("/square?type=apps", {
      replace: false,
    });
  },
);

it("keeps return available on mobile after a title loads", () => {
  mockMobile = true;
  render(<AppRoot />);
  fireEvent.click(screen.getByRole("button", { name: "com_ui_go_back" }));
  expect(mockNavigate).toHaveBeenCalledWith("/square?type=apps", {
    replace: false,
  });
});

it.each(["/square?type=apps", "/apps", "/apps/explore"])(
  "returns to %s with history expanded",
  (target) => {
    mockMobile = true;
    mockReturnTo = target;
    render(<AppRoot />);
    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    fireEvent.click(screen.getByRole("button", { name: "com_ui_go_back" }));
    expect(mockNavigate).toHaveBeenCalledWith(target, {
      replace: target === "/apps",
    });
  },
);

it("opens the desktop app sidebar over narrow content and closes it with Escape", () => {
  mockNarrow = true;
  const view = render(<AppRoot />);
  const history = screen.getByRole("button", { name: "App history" });
  expect(screen.queryByText("App sidebar")).toBeNull();
  expect(history).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(history);
  expect(screen.getByText("App sidebar").closest("#chat-history-nav")).toHaveClass("absolute");
  expect(history).toHaveAttribute("aria-expanded", "true");
  expect(view.container.querySelector(".dsh-mobile-chat-header")).toBeNull();
  fireEvent.keyDown(screen.getByRole("button", { name: "Start app chat" }), { key: "Escape" });
  expect(history).toHaveFocus();
  expect(screen.queryByText("App sidebar")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "com_ui_go_back" }));
  expect(mockNavigate).toHaveBeenCalledWith("/square?type=apps", { replace: false });
});

it.each([true, false])(
  "preserves the docked sidebar choice %s after starting a chat in narrow desktop content",
  (visible) => {
    mockSidebarVisible = visible;
    const view = render(<AppRoot />);
    mockNarrow = true;
    view.rerender(<AppRoot />);
    fireEvent.click(screen.getByRole("button", { name: "App history" }));
    fireEvent.click(screen.getByRole("button", { name: "Start app chat" }));
    expect(screen.queryByText("App sidebar")).toBeNull();
    mockNarrow = false;
    view.rerender(<AppRoot />);
    expect(screen.getByText("App sidebar").closest("#chat-history-nav")).toHaveClass(
      visible ? "w-[240px]" : "w-0",
    );
  },
);

it("closes the desktop overlay on widening and starts closed if narrowed again", () => {
  mockNarrow = true;
  const view = render(<AppRoot />);
  fireEvent.click(screen.getByRole("button", { name: "App history" }));
  mockNarrow = false;
  view.rerender(<AppRoot />);
  expect(screen.getByText("App sidebar").closest("#chat-history-nav")).not.toHaveClass("absolute");
  mockNarrow = true;
  view.rerender(<AppRoot />);
  expect(screen.queryByText("App sidebar")).toBeNull();
  expect(screen.getByRole("button", { name: "App history" })).toHaveAttribute("aria-expanded", "false");
});

it("removes the entire chat bar and open history when a mobile App takes over the header", () => {
  mockMobile = true;
  mockNarrow = true;
  const view = render(<AppRoot />);
  expect(view.container.querySelector(".dsh-mobile-chat-header")).not.toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
  expect(screen.getByRole("region")).toBeVisible();
  mockHostChatHeader = true;
  view.rerender(<AppRoot />);
  expect(view.container.querySelector(".dsh-mobile-chat-header")).toBeNull();
  expect(screen.queryByRole("region")).toBeNull();
  const conversation = screen.getByText("Conversation content");
  expect(conversation).toBeVisible();
  expect(conversation.parentElement?.previousElementSibling).toBeNull();
  mockHostChatHeader = false;
  view.rerender(<AppRoot />);
  expect(view.container.querySelector(".dsh-mobile-chat-header")).not.toBeNull();
  expect(screen.queryByRole("region")).toBeNull();
});

it("leaves the wide layout's floating back button to the mobile App host", () => {
  mockMobile = true;
  mockCompact = false;
  mockSidebarVisible = false;
  const view = render(<AppRoot />);
  expect(screen.getByRole("button", { name: "com_ui_go_back" })).toBeVisible();

  mockHostChatHeader = true;
  view.rerender(<AppRoot />);
  expect(screen.queryByRole("button", { name: "com_ui_go_back" })).toBeNull();
  expect(screen.getByText("Conversation content")).toBeVisible();
});

it.each([true, false])("reserves title space for the back button when the sidebar is %s", (visible) => {
  mockMobile = true;
  mockCompact = false;
  mockSidebarVisible = visible;
  const view = render(<AppRoot />);
  expect(screen.queryAllByRole("button", { name: "com_ui_go_back" })).toHaveLength(visible ? 0 : 1);
  expect(view.container.innerHTML.includes("dsh-chat-header]:!pl-16")).toBe(!visible);
});
