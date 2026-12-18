import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { getPrivacySettings, previewPrivacy, savePrivacySettings } from "@/controllers/API/privacyRedaction";
import { PrivacyRedaction } from "./PrivacyRedaction";

vi.mock("@/controllers/API/privacyRedaction", () => ({
  getPrivacySettings: vi.fn(),
  previewPrivacy: vi.fn(),
  savePrivacySettings: vi.fn(),
}));
vi.mock("@/pages/LogPage/PrivacyAuditPanel", () => ({ PrivacyAuditPanel: () => <div>audit</div> }));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

it("edits a rule in the drawer, previews unsaved changes, and persists only on page save", async () => {
  const profile = {
    rules: { enabled: true, builtin: { EMAIL: { enabled: true, action: "mask" as const } }, custom: [] },
    exemptions: {},
  };
  vi.mocked(getPrivacySettings).mockResolvedValue(profile);
  vi.mocked(previewPrivacy).mockResolvedValue({
    text: "{{PROJECT_CODE_abc123xy}}", blocked: false, kinds: [], counts: { PROJECT_CODE: 1 },
  });
  vi.mocked(savePrivacySettings).mockResolvedValue(profile);
  render(<PrivacyRedaction />);
  fireEvent.click(await screen.findByRole("button", { name: "privacy.add" }));
  fireEvent.change(screen.getByLabelText("privacy.kind"), { target: { value: "project_code" } });
  fireEvent.change(screen.getByLabelText("privacy.expression"), { target: { value: "PRJ-\\d{6}" } });
  fireEvent.click(screen.getAllByRole("button", { name: "privacy.save" }).at(-1)!);
  expect(savePrivacySettings).not.toHaveBeenCalled();
  expect(screen.getByRole("rowheader", { name: "PROJECT_CODE" })).toBeVisible();

  const allowlist = screen.getByLabelText("privacy.newExemption");
  expect(allowlist).toHaveAttribute("type", "text");
  fireEvent.change(allowlist, { target: { value: "support@example.com" } });
  fireEvent.keyDown(allowlist, { key: "Enter" });
  expect(screen.getByText("support@example.com")).toBeVisible();
  await waitFor(() => expect(previewPrivacy).toHaveBeenCalledWith(
    expect.objectContaining({ custom: [expect.objectContaining({ kind: "PROJECT_CODE" })] }),
    expect.any(String), ["support@example.com"], [], expect.any(AbortSignal),
  ));
  expect(await screen.findByText("PROJECT_CODE ×1")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "privacy.save" }));
  await waitFor(() => expect(savePrivacySettings).toHaveBeenCalledWith(
    expect.objectContaining({ custom: [expect.objectContaining({ kind: "PROJECT_CODE", mode: "regex" })] }),
    ["support@example.com"], [],
  ));
});
