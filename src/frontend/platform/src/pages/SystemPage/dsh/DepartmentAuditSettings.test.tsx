import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AuditDepartment, AuditModeSnapshot } from "@/types/dshModelAudit";
const api = vi.hoisted(() => ({ mode: vi.fn(), save: vi.fn(), departments: vi.fn() }));
vi.mock("@/controllers/API/dshModelAudit", () => ({ getAuditMode: api.mode, saveAuditMode: api.save }));
vi.mock("@/controllers/API/dshAuditDepartments", () => ({ getAuditDepartments: api.departments }));
import { ModelAuditMode } from "./ModelAuditMode";
import { DepartmentAuditSettings } from "./DepartmentAuditSettings";
const key = "dsh.modelAuditView.departments.";
function department(id: number, name: string, extra: Partial<AuditDepartment> = {}): AuditDepartment {
  return { department_id: id, name, parent_id: null, has_children: false, configured_mode: "INHERIT",
    effective_mode: "METADATA", inherited_from: { type: "TENANT", id: 1 }, path: [{ department_id: id, name }], ...extra };
}
const finance = department(10, "Finance", { has_children: true });
const hr = department(20, "HR", { configured_mode: "OFF", effective_mode: "OFF", inherited_from: null });
const payroll = department(11, "Payroll", { parent_id: 10, configured_mode: "CONTENT", effective_mode: "CONTENT",
  inherited_from: null, path: [...finance.path, { department_id: 11, name: "Payroll" }] });
const page = (items: AuditDepartment[], version = 1, next_cursor: string | null = null) => ({ items, version, next_cursor });
beforeEach(() => {
  vi.resetAllMocks();
  api.mode.mockResolvedValue({ mode: "METADATA", version: 1, content_available: true });
  api.save.mockResolvedValue({ mode: "METADATA", version: 2, content_available: true });
  api.departments.mockImplementation(async (_tenant, query) => page(query.parent_id === 10 ? [payroll]
    : query.keyword ? [hr] : [finance, hr]));
});
async function open(canConfigure = true) {
  const view = render(<ModelAuditMode tenantId={1} canConfigure={canConfigure} />);
  await screen.findByRole("combobox");
  fireEvent.click(screen.getByRole("button", { name: key + "expand " + key + "company" }));
  await screen.findByTestId("audit-department-10");
  return view;
}
function row(id: number) { return screen.getByTestId("audit-department-" + id); }
async function select(combo: HTMLElement, mode: string, root = false) {
  fireEvent.keyDown(combo, { key: "ArrowDown" });
  const label = mode === "INHERIT" ? key + "inherit" : mode === "OFF" ? key + (root ? "stopAll" : "stop") : "dsh.modelAuditView.modes." + mode;
  fireEvent.click(await screen.findByRole("option", { name: label }));
}
const saveButton = () => screen.getByRole("button", { name: "dsh.save" });

describe("demo-style department audit configuration", () => {
  it("starts at the company row and only loads children after expansion", async () => {
    render(<ModelAuditMode tenantId={1} canConfigure />);
    await screen.findByRole("combobox");
    expect(api.departments).not.toHaveBeenCalled();
    expect(screen.queryByTestId("audit-department-10")).toBeNull();
    expect(screen.queryByRole("button", { name: "dsh.modelAuditView.configure" })).toBeNull();
  });
  it("keeps edits across collapsed branches and search, then saves only changed departments", async () => {
    await open();
    await select(within(row(10)).getByRole("combobox"), "OFF");
    fireEvent.click(screen.getByRole("button", { name: key + "expand Finance" }));
    await screen.findByTestId("audit-department-11");
    await select(within(row(11)).getByRole("combobox"), "INHERIT");
    fireEvent.click(screen.getByRole("button", { name: key + "collapse Finance" }));
    fireEvent.change(screen.getByRole("searchbox", { name: key + "search" }), { target: { value: "HR" } });
    await waitFor(() => expect(api.departments).toHaveBeenCalledWith(1, expect.objectContaining({ keyword: "HR", parent_id: undefined }), expect.any(AbortSignal)));
    await waitFor(() => expect(screen.queryByTestId("audit-department-10")).toBeNull());
    await select(within(row(20)).getByRole("combobox"), "INHERIT");
    fireEvent.click(saveButton());
    await waitFor(() => expect(api.save).toHaveBeenCalledWith(1, expect.objectContaining({ version: 1 }), undefined,
      [{ department_id: 10, mode: "OFF" }, { department_id: 11, mode: "INHERIT" }, { department_id: 20, mode: "INHERIT" }]));
  });
  it("keeps an explicit equal-mode override distinct from inheritance", async () => {
    await open();
    await select(within(row(10)).getByRole("combobox"), "METADATA");
    expect(saveButton()).toBeEnabled();
    await select(within(row(10)).getByRole("combobox"), "INHERIT");
    expect(saveButton()).toBeDisabled();
    await select(within(row(10)).getByRole("combobox"), "METADATA");
    await select(screen.getByRole("combobox", { name: "dsh.modelAuditView.mode" }), "CONTENT", true);
    fireEvent.click(saveButton());
    await waitFor(() => expect(api.save).toHaveBeenCalledWith(1, expect.objectContaining({ version: 1 }), "CONTENT",
      [{ department_id: 10, mode: "METADATA" }]));
  });
  it("shows root OFF while retaining department settings for re-enabling", async () => {
    api.mode.mockResolvedValue({ mode: "OFF", version: 1, content_available: true });
    await open();
    expect(screen.getByText(key + "rootOff")).toBeVisible();
    expect(within(row(10)).getByRole("combobox")).toBeDisabled();
    await select(screen.getByRole("combobox", { name: "dsh.modelAuditView.mode" }), "METADATA", true);
    expect(within(row(10)).getByRole("combobox")).toBeEnabled();
    expect(within(row(10)).getByRole("combobox")).toHaveTextContent("dsh.modelAuditView.modes.METADATA");
  });
  it("disables CONTENT with missing keys but allows lowering a department under an unchanged CONTENT default", async () => {
    api.mode.mockResolvedValue({ mode: "CONTENT", version: 1, content_available: false });
    await open();
    fireEvent.click(screen.getByRole("button", { name: key + "expand Finance" }));
    await screen.findByTestId("audit-department-11");
    fireEvent.keyDown(within(row(11)).getByRole("combobox"), { key: "ArrowDown" });
    expect(await screen.findByRole("option", { name: "dsh.modelAuditView.modes.CONTENT" })).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(screen.getByRole("option", { name: key + "stop" }));
    fireEvent.click(saveButton());
    await waitFor(() => expect(api.save).toHaveBeenCalledWith(1, expect.objectContaining({ version: 1 }), undefined,
      [{ department_id: 11, mode: "OFF" }]));
  });
  it("keeps policy controls readonly while letting readers expand the tree", async () => {
    await open(false);
    expect(screen.getByText(key + "readOnly")).toBeVisible();
    screen.getAllByRole("combobox").forEach((combo) => {
      expect(combo).toBeDisabled(); fireEvent.keyDown(combo, { key: "ArrowDown" });
    });
    expect(screen.queryByRole("option")).toBeNull();
    expect(screen.queryByRole("button", { name: "dsh.save" })).toBeNull();
    expect(api.save).not.toHaveBeenCalled();
  });
  it("blocks stale versions and reloads the latest snapshot", async () => {
    api.departments.mockResolvedValue(page([finance], 2));
    await open();
    expect(screen.getByText(key + "stale")).toBeVisible();
    expect(within(row(10)).getByRole("combobox")).toBeDisabled();
    api.mode.mockResolvedValue({ mode: "METADATA", version: 2, content_available: true });
    fireEvent.click(screen.getByRole("button", { name: key + "reload" }));
    await waitFor(() => expect(screen.queryByText(key + "stale")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: key + "expand " + key + "company" }));
    await screen.findByTestId("audit-department-10");
    expect(within(row(10)).getByRole("combobox")).toBeEnabled();
  });
  it("retries failed branches instead of presenting a false empty state", async () => {
    api.departments.mockRejectedValueOnce(new Error("private diagnostic"));
    render(<ModelAuditMode tenantId={1} canConfigure />);
    await screen.findByRole("combobox");
    fireEvent.click(screen.getByRole("button", { name: key + "expand " + key + "company" }));
    await screen.findByText(key + "loadError");
    expect(screen.queryByText(key + "empty")).toBeNull();
    expect(screen.queryByText("private diagnostic")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "dsh.refresh" }));
    await screen.findByTestId("audit-department-10");
  });
  it("appends paged children without dropping previous drafts", async () => {
    api.departments.mockImplementation(async (_tenant, query) => query.cursor ? page([hr]) : page([finance], 1, "10"));
    await open();
    await select(within(row(10)).getByRole("combobox"), "OFF");
    fireEvent.click(screen.getByRole("button", { name: key + "loadMore" }));
    await screen.findByTestId("audit-department-20");
    expect(row(10)).toBeVisible();
    await select(within(row(20)).getByRole("combobox"), "INHERIT");
    fireEvent.click(saveButton());
    await waitFor(() => expect(api.save).toHaveBeenCalledWith(1, expect.any(Object), undefined,
      [{ department_id: 10, mode: "OFF" }, { department_id: 20, mode: "INHERIT" }]));
  });
  it("reloads persisted policy and clears drafts on save failure", async () => {
    await open();
    await select(within(row(10)).getByRole("combobox"), "OFF");
    api.save.mockRejectedValueOnce(new Error("conflict"));
    api.mode.mockResolvedValue({ mode: "CONTENT", version: 2, content_available: true });
    fireEvent.click(saveButton());
    await waitFor(() => expect(screen.getByRole("combobox", { name: "dsh.modelAuditView.mode" })).toHaveTextContent("dsh.modelAuditView.modes.CONTENT"));
    expect(screen.queryByTestId("audit-department-10")).toBeNull();
    expect(saveButton()).toBeDisabled();
    expect(screen.getByText("dsh.modelAuditView.loadError")).toBeVisible();
  });
  it("discards parent and child edits together without sending requests", async () => {
    await open();
    await select(within(row(10)).getByRole("combobox"), "OFF");
    fireEvent.click(screen.getByRole("button", { name: key + "discard" }));
    expect(saveButton()).toBeDisabled();
    expect(within(row(10)).getByRole("combobox")).toHaveTextContent("dsh.modelAuditView.modes.METADATA");
    expect(api.save).not.toHaveBeenCalled();
  });
  it("ignores an old save after the management scope changes", async () => {
    const view = await open();
    await select(within(row(10)).getByRole("combobox"), "OFF");
    let finish!: (value: AuditModeSnapshot) => void;
    api.save.mockImplementationOnce(() => new Promise<AuditModeSnapshot>((resolve) => { finish = resolve; }));
    fireEvent.click(saveButton());
    api.mode.mockResolvedValue({ mode: "OFF", version: 1, content_available: true });
    view.rerender(<ModelAuditMode tenantId={2} canConfigure />);
    await screen.findByText(key + "rootOff");
    await act(async () => finish({ mode: "CONTENT", version: 99, content_available: true }));
    expect(screen.getByText(key + "rootOff")).toBeVisible();
    expect(saveButton()).toBeDisabled();
    expect(screen.queryByTestId("audit-department-10")).toBeNull();
  });
  it("keeps existing drafts editable at the 100-department batch limit", async () => {
    api.departments.mockResolvedValue(page([finance, department(101, "Next batch")]));
    const changes = Object.fromEntries(Array.from({ length: 100 }, (_, index) =>
      [index + 1, { department_id: index + 1, mode: "OFF" as const }]));
    render(<DepartmentAuditSettings tenantId={1} version={1} rootMode="METADATA" savedRootMode="METADATA" contentAvailable canConfigure
      busy={false} stale={false} changes={changes} onRootChange={vi.fn()} onChange={vi.fn()} onStale={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: key + "expand " + key + "company" }));
    await screen.findByTestId("audit-department-101");
    expect(within(row(10)).getByRole("combobox")).toBeEnabled();
    expect(within(row(101)).getByRole("combobox")).toBeDisabled();
  });

  it("retains loaded siblings and drafts when the next page fails, then retries the same cursor", async () => {
    api.departments.mockResolvedValueOnce(page([finance], 1, "10"))
      .mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(page([hr]));
    await open();
    await select(within(row(10)).getByRole("combobox"), "OFF");
    fireEvent.click(screen.getByRole("button", { name: key + "loadMore" }));
    await screen.findByText(key + "loadError");
    expect(within(row(10)).getByRole("combobox")).toHaveTextContent(key + "stop");
    fireEvent.click(screen.getByRole("button", { name: "dsh.refresh" }));
    await screen.findByTestId("audit-department-20");
    expect(row(10)).toBeVisible();
    expect(api.departments).toHaveBeenLastCalledWith(1, expect.objectContaining({ cursor: "10" }), expect.any(AbortSignal));
    expect(saveButton()).toBeEnabled();
  });

  it("aborts directory requests and ignores late rows after scope changes", async () => {
    let finish!: (value: ReturnType<typeof page>) => void;
    api.departments.mockImplementationOnce(() => new Promise<ReturnType<typeof page>>((resolve) => { finish = resolve; }));
    const view = render(<ModelAuditMode tenantId={1} canConfigure />);
    await screen.findByRole("combobox");
    fireEvent.click(screen.getByRole("button", { name: key + "expand " + key + "company" }));
    await waitFor(() => expect(api.departments).toHaveBeenCalledTimes(1));
    const signal = api.departments.mock.calls[0][2] as AbortSignal;
    view.rerender(<ModelAuditMode tenantId={2} canConfigure />);
    await screen.findByRole("combobox");
    expect(signal.aborted).toBe(true);
    await act(async () => finish(page([finance])));
    expect(screen.queryByTestId("audit-department-10")).toBeNull();
  });
});
