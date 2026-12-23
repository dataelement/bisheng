import type { DataColumn, DataRule, DataTable } from "@/controllers/API/dataSource";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TableDetail } from "./TableDetail";

const api = vi.hoisted(() => ({ rules: vi.fn(), saveRules: vi.fn(), update: vi.fn(), confirm: vi.fn() }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string, values?: object) => (values ? `${key} ${Object.values(values).join(" ")}` : key) }),
}));
vi.mock("@/controllers/API/dataSource", () => ({
  getDataRulesApi: api.rules, saveDataRulesApi: api.saveRules, updateDataTableApi: api.update,
}));
vi.mock("@/components/bs-ui/alertDialog/useConfirm", () => ({ bsConfirm: api.confirm }));
vi.mock("./offerUseGrant", () => ({ offerUseGrant: vi.fn() }));
vi.mock("./PreviewDialog", () => ({ PreviewDialog: () => null }));
vi.mock("./RuleDialog", () => ({ RuleDialog: () => null }));

const column = (name: string): DataColumn => ({ name, type: "text", kind: "text", label: "", description: "", missing: false, is_new: false });
const table: DataTable = {
  id: "t1", name: "customers", label: "", description: "", is_open: true, missing: false, rule_count: 2, has_broken_rule: false,
  columns: [column("name"), column("phone")],
};
const rule = (id: string, phone: "visible" | "masked", type: "user" | "everyone" = "user"): DataRule => ({
  id, name: id,
  body: { subjects: [{ type, id: 1, name: id, include_children: false }], all_rows: true, match: "all", conditions: [], columns: { name: "visible", phone } },
});

function show(patch: Partial<DataTable> = {}) {
  const router = createMemoryRouter(
    [{ path: "/a", element: <TableDetail sourceId="s1" table={{ ...table, ...patch }} onChanged={vi.fn()} /> }, { path: "/b", element: <p>elsewhere</p> }],
    { initialEntries: ["/a"] },
  );
  render(<QueryClientProvider client={new QueryClient()}><RouterProvider router={router} /></QueryClientProvider>);
  return router;
}
beforeEach(() => {
  vi.clearAllMocks();
  api.rules.mockResolvedValue([rule("first", "visible"), rule("second", "masked")]);
  api.saveRules.mockImplementation(async (_source: string, _table: string, rules: DataRule[]) => rules);
  api.update.mockResolvedValue(table);
});
afterEach(cleanup);
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("says for every field what each rule gives, without opening a rule", async () => {
  show();
  expect(await screen.findByRole("button", { name: "ruleAccess 2 columnMode.masked" })).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "ruleAccess 1 columnMode.visible" })).toHaveLength(2);
  expect(screen.getByText("everyoneElse")).toBeInTheDocument();
});

it("marks the rules behind one for everyone as never applied", async () => {
  api.rules.mockResolvedValue([rule("all", "visible", "everyone"), rule("late", "visible")]);
  show();
  expect(await screen.findByText("unreachable")).toBeInTheDocument();
  expect(screen.queryByText("everyoneElse")).not.toBeInTheDocument();
});

it("saves all texts of the table at once, and typing a value back is no change", async () => {
  show();
  type("name businessName", "Customer");
  type("phone note", "Mobile");
  expect(screen.getByRole("region", { name: "unsaved 2" })).toBeInTheDocument();
  type("phone note", "");
  fireEvent.click(within("save"));
  await waitFor(() => expect(api.update).toHaveBeenCalledTimes(1));
  expect(api.update.mock.calls[0][2].columns).toEqual([
    { name: "name", label: "Customer", description: "" }, { name: "phone", label: "", description: "" },
  ]);
});

it("asks before unsaved texts are lost", async () => {
  const router = show();
  type("name businessName", "Customer");
  void router.navigate("/b");
  await waitFor(() => expect(api.confirm).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("elsewhere")).not.toBeInTheDocument();
  api.confirm.mock.calls[0][0].onOk(vi.fn());
  expect(await screen.findByText("elsewhere")).toBeInTheDocument();
});

it("explains a closed table and asks for no rules", () => {
  show({ is_open: false });
  expect(screen.getByText("closedTitle")).toBeInTheDocument();
  expect(api.rules).not.toHaveBeenCalled();
});

const within = (name: string) => screen.getByRole("button", { name });
