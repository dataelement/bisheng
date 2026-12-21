import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PrivacyAuditPanel } from "./PrivacyAuditPanel";

const getReport = vi.hoisted(() => vi.fn());
vi.mock("@/controllers/API/privacyRedaction", () => ({ getPrivacyAudit: getReport }));
vi.mock("@/contexts/locationContext", async () => ({
  locationContext: (await import("react")).createContext({ appConfig: { multiTenantEnabled: true } }),
}));
afterEach(cleanup);

it("compares masked hits, marks warnings and filters by user", async () => {
  getReport.mockResolvedValue({
    counts: { rewritten: 12, values: 21, total: 52 },
    types: { EMAIL: 21 },
    items: [
      { request_id: "request-1", user_id: 9, user_name: "Zhang", tenant_id: 3, tenant_name: "HQ",
        app_id: "bot", app_name: "Expense Assistant", model_id: 932, model_name: "Reasoner", create_time: "2026-12-08T14:32:05", scene: "assistant", sent: true, hits: [
        { kind: "EMAIL", action: "mask", token: "{{EMAIL_abcdefgh}}", preview: "ops@***", length: 13 },
        { kind: "TOKEN", action: "warn", preview: "***", length: 20 },
      ] },
      { request_id: "request-2", user_id: 9, app_id: "linsight", scene: "assistant", sent: false, hits: [
        { kind: "EMAIL", action: "block", preview: "abc@***", length: 15 },
      ] },
    ],
  });
  render(<PrivacyAuditPanel />);
  expect(await screen.findByRole("table")).toBeVisible();
  const table = screen.getByRole("table");
  expect(within(table).getAllByRole("columnheader")).toHaveLength(8);
  for (const name of ["12-08 14:32:05", "Zhang", "HQ", "Expense Assistant", "Reasoner"]) {
    expect(within(table).getByText(name)).toBeVisible();
  }
  expect(table).not.toHaveTextContent(/linsight|932/);
  expect(screen.getByText("EMAIL ×1、TOKEN ×1")).toBeVisible();
  fireEvent.click(await screen.findByRole("button", { name: /request-1/ }));
  const first = screen.getByRole("dialog", { name: "privacy.requestDetail" });
  for (const name of ["Zhang", "HQ", "Expense Assistant", "Reasoner"]) expect(first).toHaveTextContent(name);
  const token = within(first).getByText("{{EMAIL_abcdefgh}}");
  expect(token).toBeVisible();
  expect(within(first).getByText(/privacy.originalSent/)).toBeVisible();
  fireEvent.mouseEnter(token);
  expect(within(first).getByText(/ops@/)).toHaveClass("bg-primary/25");
  fireEvent.click(within(first).getByRole("button", { name: "Close" }));
  fireEvent.click(await screen.findByRole("button", { name: /request-2/ }));
  const blocked = screen.getByRole("dialog", { name: "privacy.requestDetail" });
  expect(within(blocked).getAllByText("privacy.unsent").length).toBeGreaterThan(0);
  expect(within(blocked).queryByText("{{EMAIL_abcdefgh}}")).not.toBeInTheDocument();
  fireEvent.click(within(blocked).getByRole("button", { name: "Close" }));
  fireEvent.click(screen.getByText("privacy.next"));
  await waitFor(() => expect(getReport).toHaveBeenCalledWith({ days: 7 }, 50));
  fireEvent.change(screen.getByPlaceholderText("privacy.search"), { target: { value: "Zhang" } });
  fireEvent.click(await screen.findByText("privacy.filter"));
  await waitFor(() => expect(getReport).toHaveBeenCalledWith({ days: 7, keyword: "Zhang" }, 0));
});

it("opens the shared calendar from the range field and filters by date", async () => {
  getReport.mockResolvedValue({ counts: {}, types: {}, items: [] });
  render(<PrivacyAuditPanel />);
  const range = await screen.findByRole("group", { name: "privacy.customDates" });
  fireEvent.click(range);
  expect(await screen.findByRole("dialog")).toBeVisible();
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  const [start, end] = within(range).getAllByRole("combobox");
  const today = new Date().toISOString().slice(0, 10);
  fireEvent.change(start, { target: { value: today } });
  fireEvent.change(end, { target: { value: today } });
  fireEvent.blur(end);
  fireEvent.click(screen.getByText("privacy.filter"));
  await waitFor(() => expect(getReport).toHaveBeenCalledWith({ days: 7, start: today, end: today }, 0));
});
