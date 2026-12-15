import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  fireEvent.click(await screen.findByText(/request-1/));
  expect(screen.getByText("{{EMAIL_abcdefgh}}")).toBeVisible();
  expect(screen.getByText("privacy.originalSent")).toBeVisible();
  fireEvent.click(screen.getByText(/request-2/));
  expect(screen.getByText("privacy.unsent")).toBeVisible();
  fireEvent.click(screen.getByText("privacy.next"));
  await waitFor(() => expect(getReport).toHaveBeenCalledWith({ days: 7 }, 50));
  fireEvent.change(screen.getByPlaceholderText("privacy.user"), { target: { value: "9" } });
  fireEvent.click(await screen.findByText("privacy.filter"));
  await waitFor(() => expect(getReport).toHaveBeenCalledWith({ days: 7, user_id: "9" }, 0));
});
