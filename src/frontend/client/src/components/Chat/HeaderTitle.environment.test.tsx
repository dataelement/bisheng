import { render, screen } from "@testing-library/react";
import HeaderTitle from "./HeaderTitle";

let mockChannel = "web";
let mockPathname = "/c/123";
let mockHostChatHeader = false;
let mockNarrowViewport = true;
let mockCompactViewport = true;
jest.mock("~/hooks/useClientEnvironment", () => ({
  useClientEnvironment: () => ({
    channel: mockChannel,
    capabilities: { hasHostChatHeader: mockHostChatHeader },
    layout: { isNarrowViewport: mockNarrowViewport, isCompactViewport: mockCompactViewport },
  }),
}));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
}));
jest.mock("react-router-dom", () => ({
  useLocation: () => ({ pathname: mockPathname }),
}));
jest.mock("~/utils", () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(" "),
}));
jest.mock("../Share/ShareChat", () => ({
  __esModule: true,
  default: () => <button>Share</button>,
}));

beforeEach(() => {
  mockChannel = "web";
  mockPathname = "/c/123";
  mockHostChatHeader = false;
  mockNarrowViewport = true;
  mockCompactViewport = true;
});

it("keeps title/share in narrow desktop chat where the web global top bar is absent", () => {
  mockChannel = "desktop";
  render(<HeaderTitle conversation={{ title: "Current chat" }} />);
  expect(screen.getByText("Current chat")).toBeVisible();
  expect(screen.getByRole("button", { name: "Share" })).toBeVisible();
});
it.each([true, false])("keeps the app title in a compact desktop view (narrow: %s)", (narrow) => {
  mockChannel = "desktop";
  mockNarrowViewport = narrow;
  mockPathname = "/app/123/456/5";
  render(<HeaderTitle conversation={{ title: "Current chat" }} />);
  expect(screen.getByText("Current chat")).toBeVisible();
  expect(screen.getByRole("button", { name: "Share" })).toBeVisible();
});

it("lets the compact web top bar own the title on daily chat", () => {
  mockPathname = "/c/123";
  mockNarrowViewport = true;
  render(<HeaderTitle conversation={{ title: "Current chat" }} />);
  expect(screen.queryByText("Current chat")).toBeNull();
});

it("lets the shared app shell own the title on narrow app chat", () => {
  mockPathname = "/app/123/456/5";
  mockNarrowViewport = true;
  render(<HeaderTitle conversation={{ title: "Current chat" }} />);
  expect(screen.queryByText("Current chat")).toBeNull();
});

it("does not bring back a fallback title bar when the mobile App rotates into a wide viewport", () => {
  mockNarrowViewport = false;
  const view = render(<HeaderTitle conversation={{ title: "Current chat" }} />);
  expect(screen.getByText("Current chat")).toBeVisible();
  mockHostChatHeader = true;
  view.rerender(<HeaderTitle conversation={{ title: "Current chat" }} />);
  expect(view.container).toBeEmptyDOMElement();
});
