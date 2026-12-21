import { fireEvent, render, screen } from "@testing-library/react";

import { normalizeApiError } from "@bisheng/api-client";

import { ConfirmProvider } from "~/Providers/ConfirmContext";
import { AddSourceDropdown } from "./AddSourceDropdown";

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  usePrefersMobileLayout: () => false,
}));

jest.mock("~/components/ui", () => ({
  ...jest.requireActual("~/components/ui/AlertDialog"),
}));

// Source fetching and quota calculations are unrelated to the two visible
// layers; keep the real dropdown and confirmation components in this test.
let mockSourceListError: unknown = null;

jest.mock("../hooks/useSourceManager", () => ({
  useSourceManager: () => ({
    activeTab: "official_account",
    filteredSources: [],
    handleCancel: jest.fn(),
    handleClearSearch: jest.fn(),
    handleConfirm: jest.fn(),
    isSearchMode: false,
    isSourceQuotaBlocked: () => false,
    loadMoreSources: jest.fn(),
    pendingSources: [],
    searchKeyword: "",
    selectedIds: new Set(),
    setActiveTab: jest.fn(),
    sourceQuotaLimit: 200,
    sourceQuotaUsed: 0,
    submitSearch: jest.fn(),
    toggleSource: jest.fn(),
    sourceListError: mockSourceListError,
    viewMode: "list",
    wechatLinkFailed: false,
  }),
}));

function zIndexOf(element: HTMLElement): number {
  const match = element.className.match(/(?:^|\s)z-\[(\d+)\](?:\s|$)/);
  if (!match) throw new Error("Expected an explicit z-index class");
  return Number(match[1]);
}

it("shows the close confirmation above the expanded source picker", async () => {
  render(
    <ConfirmProvider>
      <AddSourceDropdown
        sources={[]}
        onSourcesChange={jest.fn()}
        expanded
        onExpandChange={jest.fn()}
        onEnqueueCrawl={jest.fn()}
        queueInProgressCount={0}
      />
    </ConfirmProvider>,
  );

  const cancelButton = screen.getByRole("button", { name: "cancel" });
  const sourcePanel = cancelButton.closest(".absolute");
  expect(sourcePanel).not.toBeNull();

  fireEvent.click(cancelButton);

  const confirmation = await screen.findByRole("alertdialog");
  expect(zIndexOf(confirmation)).toBeGreaterThan(zIndexOf(sourcePanel as HTMLElement));
});

function renderExpanded() {
  render(
    <ConfirmProvider>
      <AddSourceDropdown
        sources={[]}
        onSourcesChange={jest.fn()}
        expanded
        onExpandChange={jest.fn()}
        onEnqueueCrawl={jest.fn()}
        queueInProgressCount={0}
      />
    </ConfirmProvider>,
  );
}

describe("subscription key not configured (19009)", () => {
  afterEach(() => {
    mockSourceListError = null;
  });

  it("shows admins the setup guide with a link", () => {
    mockSourceListError = normalizeApiError({
      status_code: 19009,
      status_message: "not configured",
      data: { setup_guide_url: "https://guide.example/setup" },
    }, { message: "not configured" });
    const open = jest.spyOn(window, "open").mockImplementation(() => null);
    renderExpanded();

    expect(screen.getByText("com_subscription.setup_guide_title")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "com_subscription.setup_guide_open" }));
    expect(open).toHaveBeenCalledWith("https://guide.example/setup", "_blank", "noopener,noreferrer");
    open.mockRestore();
  });

  it("keeps the plain notice for members", () => {
    mockSourceListError = normalizeApiError(
      { status_code: 19009, status_message: "not configured" },
      { message: "ask your admin" },
    );
    renderExpanded();

    expect(screen.queryByText("com_subscription.setup_guide_title")).not.toBeInTheDocument();
    expect(screen.getByText("ask your admin")).toBeInTheDocument();
  });
});
