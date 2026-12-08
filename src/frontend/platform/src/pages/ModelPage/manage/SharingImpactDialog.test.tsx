// F005 T031: removing children from the share list asks for confirmation; adding does not.
import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { previewSharingChange } from "@/controllers/API/llm";
import { SharingImpactDialog, useSharingConfirm } from "./SharingImpactDialog";

vi.mock("@/controllers/API/llm", () => ({ previewSharingChange: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const preview = {
  server_id: 7,
  check_complete: true,
  removed: [{
    tenant_id: 5, tenant_name: "East", sources_more: false,
    cleared_slots: [{ key: "knowledge_llm", slot_key: "embedding_model_id", model_id: 70, model_name: "emb" }],
    source_counts: { assistant: 2 }, sources: [{ type: "assistant", id: "a1", name: "Helper" }],
  }],
};

it("saves without asking when children are only added", async () => {
  const { result } = renderHook(() => useSharingConfirm());
  await expect(result.current.confirm(7, "P", [5], [5, 6])).resolves.toBe(true);
  expect(previewSharingChange).not.toHaveBeenCalled();
  expect(result.current.view).toBeNull();
});

it.each([["cancel", false], ["accept", true]] as const)("%s settles the pending save", async (action, saved) => {
  vi.mocked(previewSharingChange).mockResolvedValue(preview);
  const { result } = renderHook(() => useSharingConfirm());
  let decision: Promise<boolean> = Promise.resolve(false);
  act(() => { decision = result.current.confirm(7, "P", [5, 6], [6]); });
  expect(previewSharingChange).toHaveBeenCalledWith(7, [6]);
  await act(async () => { await Promise.resolve(); });
  expect(result.current.view).toMatchObject({ removedCount: 1, loading: false, preview });
  act(() => result.current[action]());
  await expect(decision).resolves.toBe(saved);
  expect(result.current.view).toBeNull();
});

it("lists cleared settings and affected sources per removed tenant", () => {
  render(<SharingImpactDialog view={{ providerName: "P", removedCount: 1, loading: false, preview }} onCancel={vi.fn()} onConfirm={vi.fn()} />);
  expect(screen.getByRole("rowheader", { name: "East" })).toBeInTheDocument();
  expect(screen.getByText("model.sharingImpactSlots")).toBeInTheDocument();
  expect(screen.getByText("model.sharingImpactSources")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "model.sharingImpactShowDetails" }));
  expect(screen.getByText("Helper")).toBeInTheDocument();
});

it("still lets the admin confirm when the impact cannot be read", () => {
  const onConfirm = vi.fn();
  render(<SharingImpactDialog view={{ providerName: "P", removedCount: 2, loading: false, preview: null }} onCancel={vi.fn()} onConfirm={onConfirm} />);
  expect(screen.getByText("model.sharingImpactUnavailable")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "model.sharingImpactConfirm" }));
  expect(onConfirm).toHaveBeenCalledOnce();
});
