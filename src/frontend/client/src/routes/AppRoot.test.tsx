import React from "react";
import { render, screen } from "@testing-library/react";
import AppRoot from "./AppRoot";

const mockMobileNav = jest.fn();
let mockChannel = "web";
let mockNarrow = true;

jest.mock("~/hooks/useClientEnvironment", () => ({
  useClientEnvironment: () => ({ channel: mockChannel, layout: { isNarrowViewport: mockNarrow } }),
}));
jest.mock("react-router-dom", () => ({
  useLocation: () => ({ pathname: "/app/chat/assistant/5", search: "", state: null }),
  Outlet: () => <div data-testid="outlet">Conversation content</div>,
}));
jest.mock("react-activation", () => ({ useUnactivate: () => undefined }));
jest.mock("recoil", () => ({ useRecoilState: () => [true, jest.fn()], useRecoilValue: () => false }));
jest.mock("~/store", () => ({ __esModule: true, default: { chatHistoryDrawerOpen: "drawer", chatMobileNavHiddenState: "hidden" } }));
jest.mock("~/hooks", () => ({ useAuthContext: () => ({ isAuthenticated: true }) }));
jest.mock("~/components/Nav", () => ({
  MobileNav: (props: Record<string, unknown>) => { mockMobileNav(props); return <div data-testid="mobile-nav">Mobile navigation</div>; },
}));

beforeEach(() => { mockChannel = "web"; mockNarrow = true; mockMobileNav.mockClear(); });

it("renders the shared mobile navigation on narrow web app chat", () => {
  render(<AppRoot />);
  expect(screen.getByTestId("mobile-nav")).toBeVisible();
  expect(mockMobileNav).toHaveBeenCalledWith(expect.objectContaining({ variant: "chat" }));
});

it("does not pass app-specific new-chat or back actions", () => {
  render(<AppRoot />);
  const props = mockMobileNav.mock.calls[0][0] as Record<string, unknown>;
  expect(props).not.toHaveProperty("onNewChat");
  expect(props).not.toHaveProperty("navigateToNewChatPath");
  expect(props).not.toHaveProperty("appSurfaceBackAction");
  expect(props).not.toHaveProperty("appHistoryDropdownOpen");
  expect(props).not.toHaveProperty("onToggleAppHistoryDropdown");
});

it("keeps the app conversation content mounted", () => { render(<AppRoot />); expect(screen.getByTestId("outlet")).toHaveTextContent("Conversation content"); });

it("does not render mobile navigation outside narrow web", () => {
  mockNarrow = false;
  render(<AppRoot />);
  expect(screen.queryByTestId("mobile-nav")).toBeNull();
  expect(mockMobileNav).not.toHaveBeenCalled();
});