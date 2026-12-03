// F005 T030: the share list offers active child tenants only and keeps ids it does not offer.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { getTenantsApi } from "@/controllers/API/tenant";
import { SharedTenantsField } from "./SharedTenantsField";

vi.mock("@/controllers/API/tenant", () => ({ getTenantsApi: vi.fn() }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const tenant = (id: number, tenant_name: string) => ({ id, tenant_name, tenant_code: `t${id}`, status: "active" });

function renderField(initial: number[]) {
  const changes: number[][] = [];
  function Host() {
    const [value, setValue] = useState(initial);
    return <SharedTenantsField value={value} onChange={(ids) => { changes.push(ids); setValue(ids); }} />;
  }
  render(<QueryClientProvider client={new QueryClient()}><Host /></QueryClientProvider>);
  return changes;
}

it("reads every page, leaves Root out, and counts only offered tenants", async () => {
  vi.mocked(getTenantsApi)
    .mockResolvedValueOnce({ data: [tenant(1, "Root"), tenant(5, "East")], total: 3 } as never)
    .mockResolvedValueOnce({ data: [tenant(6, "West")], total: 3 } as never);
  renderField([5, 9]);
  expect(await screen.findByText("West")).toBeInTheDocument();
  expect(screen.queryByText("Root")).not.toBeInTheDocument();
  expect(getTenantsApi).toHaveBeenCalledWith({ page: 2, page_size: 100, status: "active" });
  expect(screen.getByText("model.sharedTenantsCount")).toBeInTheDocument();
});

it("select all and clear keep a receiver that is not offered", async () => {
  vi.mocked(getTenantsApi).mockResolvedValue({ data: [tenant(5, "East"), tenant(6, "West")], total: 2 } as never);
  const changes = renderField([9]);
  await screen.findByText("West");
  fireEvent.click(screen.getByRole("button", { name: "model.sharedTenantsSelectAll" }));
  expect(changes.at(-1)).toEqual([9, 5, 6]);
  fireEvent.click(screen.getByRole("button", { name: "model.sharedTenantsClear" }));
  expect(changes.at(-1)).toEqual([9]);
});

it("filters by name and toggles one tenant", async () => {
  vi.mocked(getTenantsApi).mockResolvedValue({ data: [tenant(5, "East"), tenant(6, "West")], total: 2 } as never);
  const changes = renderField([]);
  await screen.findByText("West");
  fireEvent.change(screen.getByRole("textbox", { name: "model.sharedTenantsSearch" }), { target: { value: "we" } });
  expect(screen.queryByText("East")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(changes.at(-1)).toEqual([6]);
});
