import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PrivacyAuditPanel } from "./PrivacyAuditPanel";

const getReport = vi.hoisted(() => vi.fn());
vi.mock("@/controllers/API/privacyRedaction", () => ({ getPrivacyAudit: getReport }));
afterEach(cleanup);

it("compares masked hits, marks warnings and filters by user", async () => {
  getReport.mockResolvedValue({
    counts: { rewritten: 12, values: 21, total: 52 },
    types: { EMAIL: 21 },
    items: [
      { request_id: "request-1", user_id: 9, scene: "assistant", sent: true, hits: [
        { kind: "EMAIL", action: "mask", token: "{{EMAIL_abcdefgh}}", preview: "ops@***", length: 13 },
        { kind: "TOKEN", action: "warn", preview: "***", length: 20 },
      ] },
      { request_id: "request-2", user_id: 9, scene: "assistant", sent: false, hits: [
        { kind: "EMAIL", action: "block", preview: "abc@***", length: 15 },
      ] },
    ],
  });
  render(<PrivacyAuditPanel />);
  expect(await screen.findByRole("table")).toBeVisible();
  expect(screen.getByText("EMAIL ×1、TOKEN ×1")).toBeVisible();
  fireEvent.click(await screen.findByRole("button", { name: /request-1/ }));
  const first = screen.getByRole("dialog", { name: "privacy.requestDetail" });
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
  fireEvent.change(screen.getByPlaceholderText("privacy.user"), { target: { value: "9" } });
  fireEvent.click(await screen.findByText("privacy.filter"));
  await waitFor(() => expect(getReport).toHaveBeenCalledWith({ days: 7, user_id: "9" }, 0));
});
