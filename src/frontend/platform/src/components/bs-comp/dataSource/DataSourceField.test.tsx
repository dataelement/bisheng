import { userContext } from "@/contexts/userContext";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps, ContextType } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { DataSourceField, type DataSourceBinding } from "./DataSourceField";

const api = vi.hoisted(() => ({ selectable: vi.fn(), tables: vi.fn(), guest: vi.fn() }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@/controllers/API/dataSource", () => ({ getSelectableDataSourcesApi: api.selectable, getMyDataTablesApi: api.tables }));
vi.mock("@/controllers/API/guestLink", () => ({ getGuestLinkApi: api.guest }));
afterEach(cleanup);

const binding = (patch: Partial<DataSourceBinding> = {}): DataSourceBinding => ({
  data_source_id: "s1", data_source_name: "Sales", table_ids: null, identity: "user", ...patch,
});
function show(value: DataSourceBinding | null, userId: number, guestOpen = false) {
  api.selectable.mockResolvedValue(userId === 1 ? [{ id: "s1", name: "Sales" }] : []);
  api.tables.mockResolvedValue([{ id: "t1", name: "orders", label: "" }]);
  api.guest.mockResolvedValue({ enabled: guestOpen, system_guest_access: true });
  const props: ComponentProps<typeof DataSourceField> = { value, onChange: vi.fn(), app: { kind: "assistant", id: "a1", creatorId: 1 } };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <userContext.Provider value={{ user: { user_id: userId } } as unknown as NonNullable<ContextType<typeof userContext>>}>
        <DataSourceField {...props} />
      </userContext.Provider>
    </QueryClientProvider>,
  );
}
const creatorOption = () => screen.getByRole("radio", { name: /app.asCreator/ });

it("lets only the creator choose the creator's rights", async () => {
  show(binding(), 1);
  expect(creatorOption()).toBeEnabled();
  cleanup();
  show(binding(), 2);
  expect(creatorOption()).toBeDisabled();
});

it("keeps the name of a data source the co-editor cannot use", async () => {
  show(binding(), 2);
  expect(await screen.findByText("app.notUsable")).toBeInTheDocument();
  expect(screen.getByText("Sales")).toBeInTheDocument();
  expect(api.tables).not.toHaveBeenCalled();
});

it("says under the option what the creator's rights mean, guests included while the no-login link is on", async () => {
  show(binding({ identity: "creator" }), 1);
  expect(screen.getByText("app.asCreatorHint")).toBeInTheDocument();
  cleanup();
  show(binding({ identity: "creator" }), 1, true);
  expect(await screen.findByText("app.asCreatorGuestHint")).toBeInTheDocument();
});
