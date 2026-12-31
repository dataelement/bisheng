import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
const api = vi.hoisted(() => ({ mode: vi.fn(), save: vi.fn() }));
vi.mock("@/controllers/API/dshModelAudit", () => ({ getAuditMode: api.mode, saveAuditMode: api.save }));
import { ModelAuditMode } from "./ModelAuditMode";
const key = "dsh.modelAuditView.departments.";
beforeEach(() => {
  vi.resetAllMocks();
  api.mode.mockResolvedValue({ mode: "OFF", version: 1, content_available: false });
  api.save.mockResolvedValue({ mode: "METADATA", version: 2, content_available: false });
});
async function choose(mode: string) {
  fireEvent.keyDown(await screen.findByRole("combobox"), { key: "ArrowDown" });
  fireEvent.click(await screen.findByRole("option", { name: mode === "OFF" ? key + "stopAll" : "dsh.modelAuditView.modes." + mode }));
}
describe("audit collection editor", () => {
  it("shows the company row directly without the obsolete configure toggle", async () => {
    render(<ModelAuditMode tenantId={2} canConfigure />);
    expect(await screen.findByRole("combobox")).toHaveTextContent(key + "stopAll");
    expect(screen.getByRole("heading", { name: key + "title" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "dsh.modelAuditView.configure" })).toBeNull();
  });
  it("keeps the independent sensitive-word collection explanation available on keyboard focus", async () => {
    render(<ModelAuditMode tenantId={2} canConfigure={false} />);
    await screen.findByRole("combobox");
    fireEvent.keyDown(document.body, { key: "Tab" });
    act(() => screen.getByText(key + "title").focus());
    expect(await screen.findByRole("tooltip")).toHaveTextContent("dsh.modelAuditView.collectionHint");
  });
  it("explains missing keys, disables content and allows metadata", async () => {
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await screen.findByText("dsh.modelAuditView.contentKeyMissing");
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" });
    expect(await screen.findByRole("option", { name: "dsh.modelAuditView.modes.CONTENT" })).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(screen.getByRole("option", { name: "dsh.modelAuditView.modes.METADATA" }));
    fireEvent.click(screen.getByRole("button", { name: "dsh.save" }));
    await waitFor(() => expect(api.save).toHaveBeenCalledWith(2, expect.objectContaining({ version: 1 }), "METADATA"));
  });
  it("keeps lost-key CONTENT visible and permits stopping collection", async () => {
    api.mode.mockResolvedValue({ mode: "CONTENT", version: 2, content_available: false });
    api.save.mockResolvedValue({ mode: "OFF", version: 3, content_available: false });
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await screen.findByText("dsh.modelAuditView.contentKeyLost");
    expect(screen.getByRole("combobox")).toHaveTextContent("dsh.modelAuditView.modes.CONTENT");
    await choose("OFF");
    fireEvent.click(screen.getByRole("button", { name: "dsh.save" }));
    await screen.findByText("dsh.modelAuditView.contentKeyMissing");
    expect(api.save).toHaveBeenCalledWith(2, expect.objectContaining({ version: 2 }), "OFF");
  });
  it("allows CONTENT only with a positive current readiness result", async () => {
    api.mode.mockResolvedValue({ mode: "OFF", version: 1, content_available: true });
    api.save.mockResolvedValue({ mode: "CONTENT", version: 2, content_available: true });
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await choose("CONTENT");
    fireEvent.click(screen.getByRole("button", { name: "dsh.save" }));
    await waitFor(() => expect(api.save).toHaveBeenCalledWith(2, expect.objectContaining({ version: 1 }), "CONTENT"));
  });
  it("does not assume readiness when old responses omit it", async () => {
    api.mode.mockResolvedValue({ mode: "OFF", version: 1 });
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await screen.findByText("dsh.modelAuditView.contentReadinessUnknown");
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" });
    expect(await screen.findByRole("option", { name: "dsh.modelAuditView.modes.CONTENT" })).toHaveAttribute("aria-disabled", "true");
    expect(api.save).not.toHaveBeenCalled();
  });
  it("reloads persisted settings after a failed save without leaking diagnostics", async () => {
    api.mode.mockResolvedValueOnce({ mode: "OFF", version: 1, content_available: true })
      .mockResolvedValueOnce({ mode: "CONTENT", version: 2, content_available: false });
    api.save.mockRejectedValueOnce(new Error("synthetic private conflict"));
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await choose("METADATA");
    fireEvent.click(screen.getByRole("button", { name: "dsh.save" }));
    await screen.findByText("dsh.modelAuditView.contentKeyLost");
    expect(screen.getByRole("combobox")).toHaveTextContent("dsh.modelAuditView.modes.CONTENT");
    expect(api.mode).toHaveBeenCalledTimes(2);
    expect(screen.getByText("dsh.modelAuditView.saveError")).toHaveAttribute("role", "alert");
    expect(screen.queryByText("dsh.modelAuditView.loadError")).toBeNull();
    expect(screen.queryByText("synthetic private conflict")).toBeNull();
  });
  it("reports a real reload failure and clears the error after retry", async () => {
    api.mode.mockResolvedValueOnce({ mode: "OFF", version: 1, content_available: true })
      .mockRejectedValueOnce(new Error("read failed"));
    api.save.mockRejectedValueOnce(new Error("save failed"));
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await choose("METADATA");
    fireEvent.click(screen.getByRole("button", { name: "dsh.save" }));
    expect(await screen.findByText("dsh.modelAuditView.loadError")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: key + "reload" }));
    await screen.findByRole("combobox");
    expect(screen.queryByText("dsh.modelAuditView.loadError")).toBeNull();
    expect(screen.queryByText("dsh.modelAuditView.saveError")).toBeNull();
  });
  it("discards edits without sending an update", async () => {
    render(<ModelAuditMode tenantId={2} canConfigure />);
    await choose("METADATA");
    fireEvent.click(screen.getByRole("button", { name: key + "discard" }));
    expect(screen.getByRole("combobox")).toHaveTextContent(key + "stopAll");
    expect(screen.getByRole("button", { name: "dsh.save" })).toBeDisabled();
    expect(api.save).not.toHaveBeenCalled();
  });
  it("reloads readiness and preserves readonly permission on a new scope", async () => {
    api.mode.mockResolvedValueOnce({ mode: "CONTENT", version: 2, content_available: true })
      .mockResolvedValueOnce({ mode: "CONTENT", version: 2, content_available: false });
    const view = render(<ModelAuditMode tenantId={2} canConfigure={false} />);
    await screen.findByRole("combobox");
    view.rerender(<ModelAuditMode tenantId={3} canConfigure={false} />);
    await screen.findByText("dsh.modelAuditView.contentKeyLost");
    expect(screen.getByRole("combobox")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "dsh.save" })).toBeNull();
    expect(api.save).not.toHaveBeenCalled();
  });
});
