// F005 T032: the mount dialog shares the chosen Root providers and reports empty model settings.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { notification } from "@bisheng/ui";
import { setTenantScope } from "@/controllers/API/admin";
import { mountTenantApi } from "@/controllers/API/department";
import { MountTenantDialog } from "./MountTenantDialog";

const navigate = vi.hoisted(() => vi.fn());
vi.mock("react-router-dom", async (original) => ({ ...await original<typeof import("react-router-dom")>(), useNavigate: () => navigate }));
vi.mock("@/controllers/API/admin", () => ({ setTenantScope: vi.fn(async () => ({})) }));
vi.mock("@/controllers/API/department", () => ({ mountTenantApi: vi.fn() }));
vi.mock("@/controllers/API/tenant", () => ({ grantTenantAdminApi: vi.fn(async () => ({})) }));
vi.mock("@/controllers/API/llm", () => ({
  listRootLLMServers: vi.fn(async () => [{ id: 3, name: "Bailian" }, { id: 4, name: "DeepSeek" }]),
}));
vi.mock("@/components/bs-comp/selectComponent/DepartmentUsersSelect", () => ({
  default: ({ onChange }: { onChange: (rows: unknown[]) => void }) =>
    <button type="button" onClick={() => onChange([{ value: 8, label: "Ann" }])}>pick admin</button>,
}));
vi.mock("@bisheng/ui", async (original) => ({
  ...await original<typeof import("@bisheng/ui")>(),
  notification: { open: vi.fn() },
}));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

function renderDialog() {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <MountTenantDialog deptId={12} deptName="East" onMounted={vi.fn()} onClose={vi.fn()} />
  </MemoryRouter></QueryClientProvider>);
}

it("sends no provider unless one is picked, and keeps the choice after a failure", async () => {
  vi.mocked(mountTenantApi).mockRejectedValueOnce(new Error("busy")).mockResolvedValue({ id: 30 } as never);
  renderDialog();
  await screen.findByText("DeepSeek");
  const boxes = screen.getAllByRole("checkbox");
  expect(boxes.every((box) => box.getAttribute("aria-checked") === "false")).toBe(true);
  fireEvent.click(screen.getByText("pick admin"));
  fireEvent.click(boxes[1]);
  fireEvent.click(screen.getByRole("button", { name: "bs:tenant.mountConfirm" }));
  await waitFor(() => expect(mountTenantApi).toHaveBeenCalledWith(12, { tenant_name: "East", shared_server_ids: [4] }));
  await waitFor(() => expect(screen.getByRole("button", { name: "bs:tenant.mountConfirm" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "bs:tenant.mountConfirm" }));
  await waitFor(() => expect(mountTenantApi).toHaveBeenLastCalledWith(12, { tenant_name: "East", shared_server_ids: [4] }));
});

it("warns about empty model settings and opens them in the new tenant", async () => {
  vi.mocked(mountTenantApi).mockResolvedValue({ id: 30, model_settings_pending: [{ key: "knowledge_llm", slots: ["embedding_model_id"] }] } as never);
  renderDialog();
  await screen.findByText("DeepSeek");
  fireEvent.click(screen.getByText("pick admin"));
  fireEvent.click(screen.getByRole("button", { name: "bs:tenant.mountConfirm" }));
  await waitFor(() => expect(notification.open).toHaveBeenCalledWith(expect.objectContaining({ type: "warning", duration: 0 })));
  const pending = vi.mocked(notification.open).mock.calls.find(([options]) => options.actions?.length)![0];
  pending.actions![0].onClick();
  await waitFor(() => expect(navigate).toHaveBeenCalledWith("/model/management?systemModel=knowledge"));
  expect(setTenantScope).toHaveBeenCalledWith(30);
});
