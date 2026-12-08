import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DepartmentSettingsDialog } from "./DepartmentSettingsDialog";

const mocks = vi.hoisted(() => ({
  update: vi.fn(),
  move: vi.fn(),
  saveTraffic: vi.fn(),
  error: vi.fn(),
  confirm: vi.fn(),
  notify: vi.fn(),
  admins: vi.fn(),
  detail: vi.fn(),
  roles: vi.fn(),
  children: vi.fn(),
  path: vi.fn(),
  restore: vi.fn(),
  purge: vi.fn(),
}));
const department = {
  id: 2,
  dept_id: "product",
  name: "Product",
  parent_id: 1,
  path: "/1/2/",
  sort_order: 0,
  source: "local",
  status: "active",
  is_tenant_root: false,
  mounted_tenant_id: null,
  children: [],
};
vi.mock("@/controllers/API/department", () => ({
  getDepartmentAdminsApi: mocks.admins,
  getDepartmentApi: mocks.detail,
  getDepartmentAssignableRolesApi: mocks.roles,
  getDepartmentChildrenApi: mocks.children,
  getDepartmentPathTreeApi: mocks.path,
  updateDepartmentApi: mocks.update,
  moveDepartmentApi: mocks.move,
  deleteDepartmentApi: vi.fn(),
  purgeDepartmentApi: mocks.purge,
  restoreDepartmentApi: mocks.restore,
  unmountTenantApi: vi.fn(),
}));
vi.mock("@/controllers/API/pro", () => ({
  getDepartmentLimitDetailApi: vi.fn(async () => ({ dept_limit: 0 })),
  saveDepartmentLimitApi: mocks.saveTraffic,
}));
vi.mock("@/controllers/request", () => ({
  showApiError: mocks.error,
  handleUiRequest: (fn: () => void) => fn,
}));
vi.mock("@/components/bs-ui/alertDialog/useConfirm", () => ({
  bsConfirm: mocks.confirm,
}));
vi.mock("@/components/bs-comp/selectComponent/DepartmentUsersSelect", () => ({
  default: () => null,
}));
vi.mock("@/components/bs-comp/department/TreeDepartmentSelect", () => ({
  TreeDepartmentSelect: ({ onChange }: { onChange: (id: number) => void }) => (
    <button type="button" onClick={() => onChange(3)}>
      move-parent
    </button>
  ),
}));
vi.mock("@/components/Pro/FlowControl", () => ({ FlowControl: () => null }));
vi.mock("@bisheng/ui", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@bisheng/ui")>()),
  notification: { open: mocks.notify },
}));

beforeEach(() => {
  vi.clearAllMocks();
  mocks.update.mockResolvedValue({});
  mocks.saveTraffic.mockResolvedValue({});
  mocks.admins.mockReset().mockResolvedValue([]);
  mocks.detail.mockReset().mockResolvedValue({ ...department, default_role_ids: [] });
  mocks.roles.mockReset().mockResolvedValue([]);
  mocks.children.mockReset().mockResolvedValue([{ id: 1 }]);
  mocks.path.mockReset().mockResolvedValue({ roots: [] });
  mocks.restore.mockResolvedValue(undefined);
  mocks.purge.mockResolvedValue(undefined);
});
afterEach(cleanup);

it("opens archived settings without loading write-only policy data and keeps restore available", async () => {
  const archived = { ...department, status: "archived" };
  mocks.detail.mockResolvedValue({ ...archived, default_role_ids: [7] });
  mocks.roles.mockRejectedValue(new Error("Archived department has no assignable role policy"));
  mocks.admins.mockRejectedValue(new Error("Permission editor must stay unloaded"));
  const onChanged = vi.fn();
  render(<DepartmentSettingsDialog dept={archived} showTrafficControl onChanged={onChanged} onClose={vi.fn()} />);
  await waitFor(() => expect(mocks.detail).toHaveBeenCalledWith("product"));
  expect(screen.getByText("bs:department.archivedNotice")).toBeVisible();
  expect(screen.getByDisplayValue("Product")).toBeDisabled();
  expect(mocks.roles).not.toHaveBeenCalled();
  expect(mocks.admins).not.toHaveBeenCalled();
  expect(mocks.error).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "save" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "bs:department.permanentDelete" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "bs:department.restore" }));
  const confirmation = mocks.confirm.mock.calls[0][0] as { onOk: (close: () => void) => Promise<void> };
  await act(async () => { await confirmation.onOk(vi.fn()); });
  expect(mocks.restore).toHaveBeenCalledWith("product");
  expect(onChanged).toHaveBeenCalledOnce();
});

it("recognizes an archived visible root without requesting its out-of-scope parent", async () => {
  const archived = { ...department, status: "archived" };
  mocks.detail.mockResolvedValue({ ...archived, default_role_ids: [] });
  mocks.children.mockImplementation(async (_parent: number | null, includeArchived: boolean) => includeArchived ? [archived] : []);
  mocks.path.mockRejectedValue(new Error("Parent is outside management scope"));
  render(<DepartmentSettingsDialog dept={archived} showTrafficControl={false} onChanged={vi.fn()} onClose={vi.fn()} />);
  await waitFor(() => expect(mocks.children).toHaveBeenCalledWith(null, true));
  await waitFor(() => expect(screen.queryByText("bs:department.parentDept")).not.toBeInTheDocument());
  expect(mocks.path).not.toHaveBeenCalled();
  expect(mocks.error).not.toHaveBeenCalled();
});

it("loads role options again after an archived department is restored in the same dialog", async () => {
  const archived = { ...department, status: "archived" };
  mocks.detail.mockResolvedValue({ ...archived, default_role_ids: [] });
  const callbacks = { showTrafficControl: false, onChanged: vi.fn(), onClose: vi.fn() };
  const rendered = render(<DepartmentSettingsDialog dept={archived} {...callbacks} />);
  await waitFor(() => expect(mocks.detail).toHaveBeenCalledTimes(1));
  expect(mocks.roles).not.toHaveBeenCalled();
  mocks.detail.mockResolvedValue({ ...department, default_role_ids: [] });
  rendered.rerender(<DepartmentSettingsDialog dept={department} {...callbacks} />);
  await waitFor(() => expect(mocks.roles).toHaveBeenCalledWith("product"));
  expect(mocks.admins).toHaveBeenCalledWith("product");
  expect(screen.queryByText("bs:department.archivedNotice")).not.toBeInTheDocument();
});

it("does not move the department twice when another basic setting fails after the move", async () => {
  mocks.update.mockRejectedValueOnce(new Error("Name update rejected"));
  mocks.move.mockResolvedValue({});
  const onClose = vi.fn();
  render(
    <DepartmentSettingsDialog
      dept={department}
      showTrafficControl={false}
      onChanged={vi.fn()}
      onClose={onClose}
    />
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "save" })).not.toBeDisabled()
  );
  fireEvent.change(screen.getByDisplayValue("Product"), {
    target: { value: "Product renamed" },
  });
  fireEvent.click(screen.getByRole("button", { name: "move-parent" }));
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  await screen.findByText("bs:organization.partialBasicSave");
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(mocks.move).toHaveBeenCalledTimes(1);
  expect(mocks.update).toHaveBeenCalledTimes(2);
});

async function editBoth() {
  const onChanged = vi.fn();
  const onClose = vi.fn();
  render(
    <DepartmentSettingsDialog
      dept={department}
      showTrafficControl
      onChanged={onChanged}
      onClose={onClose}
    />
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "save" })).not.toBeDisabled()
  );
  fireEvent.change(screen.getByDisplayValue("Product"), {
    target: { value: "Product renamed" },
  });
  fireEvent.mouseDown(
    screen.getByRole("tab", { name: "bs:department.trafficControl" }),
    { button: 0, ctrlKey: false }
  );
  fireEvent.click(screen.getByRole("radio", { name: "system.limit" }));
  fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "12" } });
  fireEvent.mouseDown(
    screen.getByRole("tab", { name: "bs:department.sectionBasic" }),
    { button: 0, ctrlKey: false }
  );
  expect(screen.getByDisplayValue("Product renamed")).toBeVisible();
  return { onChanged, onClose };
}

it("retains edits across tabs and saves basic settings and traffic together", async () => {
  const callbacks = await editBoth();
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  await waitFor(() => expect(callbacks.onClose).toHaveBeenCalledOnce());
  expect(mocks.update).toHaveBeenCalledWith("product", {
    name: "Product renamed",
  });
  expect(mocks.saveTraffic).toHaveBeenCalledWith(
    expect.objectContaining({ departmentId: 2, deptLimit: 12 })
  );
  expect(callbacks.onChanged).toHaveBeenCalledOnce();
});

it("keeps failed traffic edits, reports partial success, and retries without resubmitting basic changes", async () => {
  const failure = new Error("Traffic update rejected");
  mocks.saveTraffic.mockRejectedValueOnce(failure);
  const callbacks = await editBoth();
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  await screen.findByText("bs:organization.partialSave");
  expect(callbacks.onClose).not.toHaveBeenCalled();
  expect(screen.getByRole("spinbutton")).toHaveValue("12");
  expect(mocks.error).toHaveBeenCalledWith(failure);
  expect(mocks.notify).not.toHaveBeenCalledWith(
    expect.objectContaining({ type: "success" })
  );
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  await waitFor(() => expect(callbacks.onClose).toHaveBeenCalledOnce());
  expect(mocks.update).toHaveBeenCalledTimes(1);
  expect(mocks.saveTraffic).toHaveBeenCalledTimes(2);
});

it("protects unsaved changes when closing the dialog", async () => {
  const callbacks = await editBoth();
  fireEvent.click(screen.getByRole("button", { name: "cancel" }));
  expect(mocks.confirm).toHaveBeenCalledWith(
    expect.objectContaining({ desc: "bs:organization.discardChanges" })
  );
  expect(callbacks.onClose).not.toHaveBeenCalled();
});

it("locks the form while saving so edits cannot be lost on successful close", async () => {
  let finish: (value: object) => void = () => {};
  mocks.update.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      })
  );
  const callbacks = await editBoth();
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  expect(screen.getByDisplayValue("Product renamed")).toBeDisabled();
  await act(async () => finish({}));
  await waitFor(() => expect(callbacks.onClose).toHaveBeenCalledOnce());
});

it("opens the traffic tab and blocks saving when a limit draft is invalid", async () => {
  const callbacks = await editBoth();
  fireEvent.mouseDown(
    screen.getByRole("tab", { name: "bs:department.trafficControl" }),
    { button: 0, ctrlKey: false }
  );
  const input = screen.getByRole("spinbutton");
  fireEvent.change(input, { target: { value: "" } });
  fireEvent.mouseDown(
    screen.getByRole("tab", { name: "bs:department.sectionBasic" }),
    { button: 0, ctrlKey: false }
  );
  fireEvent.click(screen.getByRole("button", { name: "save" }));
  expect(mocks.update).not.toHaveBeenCalled();
  expect(mocks.saveTraffic).not.toHaveBeenCalled();
  expect(callbacks.onClose).not.toHaveBeenCalled();
  expect(screen.getByRole("tab", { name: "bs:department.trafficControl" })).toHaveAttribute("aria-selected", "true");
  await waitFor(() => expect(input).toHaveFocus());
});
