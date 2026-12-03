// F005 T031: a save that removes child tenants waits for the impact confirmation.
import { getLLmServerDetail, updateLLmServer } from "@/controllers/API/finetune";
import { previewSharingChange } from "@/controllers/API/llm";
import { getTenantsApi } from "@/controllers/API/tenant";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ModelConfig from "./ModelConfig";

vi.mock("@bisheng/ui", async () => ({ ...await vi.importActual<typeof import("@bisheng/ui")>("@bisheng/ui"), toast: { show: vi.fn() } }));
vi.mock("@/components/bs-icons/loading", () => ({ LoadingIcon: () => null, LoadIcon: () => null }));
vi.mock("@/controllers/API/finetune", () => ({
  getLLmServerDetail: vi.fn(), updateLLmServer: vi.fn(), addLLmServer: vi.fn(), deleteLLmServer: vi.fn(),
}));
vi.mock("@/controllers/API/llm", async () => ({ ...await vi.importActual<typeof import("@/controllers/API/llm")>("@/controllers/API/llm"), previewSharingChange: vi.fn() }));
vi.mock("@/controllers/API/tenant", () => ({ getTenantsApi: vi.fn() }));
vi.mock("@/controllers/request", () => ({ captureAndAlertRequestErrorHoc: (value: unknown) => value }));
vi.mock("@/contexts/userContext", async () => ({
  userContext: (await import("react")).createContext({ user: { role: "admin", is_global_super: true } }),
}));
vi.mock("@/contexts/locationContext", async () => ({
  locationContext: (await import("react")).createContext({ appConfig: { multiTenantEnabled: true } }),
}));
vi.mock("@/hooks/useAdminScope", () => ({ useAdminScope: () => ({ scope: { scope_tenant_id: null } }) }));
vi.mock("./tabs/WorkbenchModel", () => ({ useLinsightConfig: () => ({ refetch: vi.fn() }) }));
vi.mock("./useLink", () => ({ useModelProviderInfo: () => null }));
vi.mock("./ModelDiscovery", () => ({ ModelDiscovery: () => null }));
vi.mock("./CustomForm", async () => {
  const { forwardRef, useImperativeHandle } = await import("react");
  return {
    CustomForm: forwardRef((_props, ref) => {
      useImperativeHandle(ref, () => ({ getData: () => [{ openai_api_key: "fixture" }, ""] }));
      return null;
    }),
  };
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("removing a child asks first; cancel saves nothing, confirm saves the new list", async () => {
  vi.mocked(getTenantsApi).mockResolvedValue({
    data: [{ id: 5, tenant_name: "East", tenant_code: "t5" }, { id: 6, tenant_name: "West", tenant_code: "t6" }], total: 2,
  } as never);
  vi.mocked(getLLmServerDetail).mockResolvedValue({
    id: 7, tenant_id: 1, name: "provider", type: "qwen", limit_flag: false, limit: 0, config: {},
    models: [{ id: 9, model_name: "qwen-max", model_type: "llm", config: {} }], shared_child_ids: [5, 6],
  } as never);
  vi.mocked(previewSharingChange).mockResolvedValue({ server_id: 7, removed: [], check_complete: true });
  vi.mocked(updateLLmServer).mockResolvedValue({} as never);
  render(<QueryClientProvider client={new QueryClient()}>
    <ModelConfig id={7} onGetName={vi.fn()} onBack={vi.fn()} onReload={vi.fn()} onBerforSave={vi.fn(() => false)} onAfterSave={vi.fn()} />
  </QueryClientProvider>);
  await screen.findByText("West");
  fireEvent.click(screen.getAllByRole("checkbox").find((box) => box.closest("label")?.textContent === "East")!);
  fireEvent.click(screen.getByRole("button", { name: "model.save" }));
  await waitFor(() => expect(previewSharingChange).toHaveBeenCalledWith(7, [6]));
  fireEvent.click(await screen.findByRole("button", { name: "model.cancel" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "model.sharingImpactConfirm" })).not.toBeInTheDocument());
  expect(updateLLmServer).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "model.save" }));
  fireEvent.click(await screen.findByRole("button", { name: "model.sharingImpactConfirm" }));
  await waitFor(() => expect(updateLLmServer).toHaveBeenCalledWith(expect.objectContaining({ shared_child_ids: [6] })));
});
