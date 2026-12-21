import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";

import {
  getPersonalTokenStatusApi,
  type PersonalTokenItem,
  type PersonalTokenStatus,
} from "~/api/personalToken";
import { useAiAccessUiEnabled } from "~/hooks/useVersionManagementEnabled";

import { AiAccessPane } from "./AiAccessPane";

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: { id: 7, external_id: "ext-1" } }),
}));

jest.mock("~/hooks/useVersionManagementEnabled", () => ({
  usePersonalTokenEnabled: jest.fn(() => true),
  useAiAccessUiEnabled: jest.fn(() => true),
}));

jest.mock("~/api/personalToken", () => ({
  getPersonalTokenStatusApi: jest.fn(),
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

describe("AiAccessPane", () => {
  beforeEach(() => {
    jest.mocked(useAiAccessUiEnabled).mockReturnValue(true);
    jest.mocked(getPersonalTokenStatusApi).mockResolvedValue(
      status(true, token(1, "Personal access token")),
    );
  });

  it("renders nothing when the deployment does not whitelist the user", async () => {
    // The AI-assistant section is behind a server-side whitelist. Rendering
    // it for everyone would hand the entry to every employee of the tenant.
    jest.mocked(useAiAccessUiEnabled).mockReturnValue(false);

    const { container } = renderPane();

    expect(container.firstChild).toBeNull();
    await waitFor(() => expect(getPersonalTokenStatusApi).not.toHaveBeenCalled());
  });

  it("shows only the personal key block, with no Qwen Office connection block", async () => {
    renderPane();

    expect(await screen.findByText(/com_ai_access.status_label/)).toBeTruthy();
    expect(screen.queryByText("com_ai_access.mcp_title")).toBeNull();
  });
});
