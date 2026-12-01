import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import {
  deleteMcpTokenApi,
  getMcpTokenStatusApi,
  getPersonalTokenStatusApi,
  type PersonalTokenItem,
  type PersonalTokenStatus,
} from "~/api/personalToken";
import { useAiAccessUiEnabled } from "~/hooks/useVersionManagementEnabled";

import { AiAccessPane } from "./AiAccessPane";

const mockConfirm = jest.fn();
const mockShowToast = jest.fn();

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: { id: 7, external_id: "ext-1" } }),
}));

jest.mock("~/hooks/useVersionManagementEnabled", () => ({
  usePersonalTokenEnabled: jest.fn(() => true),
  useAiAccessUiEnabled: jest.fn(() => true),
}));

jest.mock("~/Providers/ConfirmContext", () => ({
  useConfirm: () => mockConfirm,
}));

jest.mock("~/Providers/ToastContext", () => ({
  useToastContext: () => ({ showToast: mockShowToast }),
}));

jest.mock("~/api/personalToken", () => ({
  getMcpTokenStatusApi: jest.fn(),
  getPersonalTokenStatusApi: jest.fn(),
  deleteMcpTokenApi: jest.fn(),
}));

jest.mock("~/components/PersonalTokenDialog", () => ({
  PersonalTokenDialog: () => null,
}));

jest.mock("react-router-dom", () => ({
  ...jest.requireActual("react-router-dom"),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
}));

function token(id: number, name: string): PersonalTokenItem {
  return {
    id,
    name,
    key_mask: "bs-pat-********abcd",
    scopes: ["knowledge:read"],
    expires_at: "2027-01-01T00:00:00",
    revoked_at: null,
    last_used_at: null,
    is_valid: true,
    create_time: "2026-11-30T00:00:00",
  };
}

function status(enabled: boolean, item: PersonalTokenItem | null): PersonalTokenStatus {
  return {
    enabled,
    token: item,
    holder_is_admin: false,
    data_scope: "all_visible",
    ttl_days: 365,
  };
}

function renderPane() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AiAccessPane />
    </QueryClientProvider>,
  );
}

describe("AiAccessPane — the MCP slot", () => {
  beforeEach(() => {
    jest.mocked(useAiAccessUiEnabled).mockReturnValue(true);
    mockConfirm.mockReset();
    mockConfirm.mockResolvedValue(true);
    mockShowToast.mockReset();
    jest.mocked(getPersonalTokenStatusApi).mockResolvedValue(
      status(true, token(1, "Personal access token")),
    );
    jest.mocked(getMcpTokenStatusApi).mockResolvedValue(
      status(true, token(2, "MCP access token")),
    );
    jest.mocked(deleteMcpTokenApi).mockResolvedValue({ revoked: 1 });
  });

  it("renders nothing when the deployment does not whitelist the user", async () => {
    // The AI-assistant section is behind a server-side whitelist. Rendering
    // it for everyone would hand the entry to every employee of the tenant.
    jest.mocked(useAiAccessUiEnabled).mockReturnValue(false);

    renderPane();

    expect(screen.queryByText("com_ai_access.mcp_title")).toBeNull();
    await waitFor(() => expect(getMcpTokenStatusApi).not.toHaveBeenCalled());
  });

  it("keeps the MCP block reachable when the tenant switched personal tokens off", async () => {
    // The tenant switch only governs the self-signed token. A connector token
    // that is already out there must still be revocable by its holder.
    jest.mocked(getPersonalTokenStatusApi).mockResolvedValue(status(false, null));

    renderPane();

    expect(await screen.findByText("com_ai_access.mcp_title")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "com_ai_access.mcp_disconnect" }),
    ).toBeTruthy();
  });

  it("hides the disconnect button when there is no MCP token", async () => {
    jest.mocked(getMcpTokenStatusApi).mockResolvedValue(status(true, null));

    renderPane();

    expect(await screen.findByText("com_ai_access.mcp_title")).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "com_ai_access.mcp_disconnect" }),
    ).toBeNull();
  });

  it("asks for confirmation once even when the button is clicked twice", async () => {
    // Two confirmations would overwrite each other: the first dialog's
    // promise would never resolve.
    renderPane();

    const button = await screen.findByRole("button", {
      name: "com_ai_access.mcp_disconnect",
    });
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => expect(deleteMcpTokenApi).toHaveBeenCalledTimes(1));
    expect(mockConfirm).toHaveBeenCalledTimes(1);
  });

  it("revokes the MCP token without touching the self-signed one", async () => {
    renderPane();

    const button = await screen.findByRole("button", {
      name: "com_ai_access.mcp_disconnect",
    });
    fireEvent.click(button);

    await waitFor(() => expect(deleteMcpTokenApi).toHaveBeenCalledTimes(1));
    expect(mockShowToast).toHaveBeenCalled();
  });
});
