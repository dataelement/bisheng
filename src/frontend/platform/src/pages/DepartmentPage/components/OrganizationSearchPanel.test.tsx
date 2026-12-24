import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OrganizationSearchPanel } from "./OrganizationSearchPanel";

const mocks = vi.hoisted(() => ({ search: vi.fn(), error: vi.fn() }));
vi.mock("@/controllers/API/organization", () => ({
  searchOrganizationApi: mocks.search,
}));
vi.mock("@/controllers/request", () => ({ showApiError: mocks.error }));

const member = {
  user_id: 25,
  user_name: "Ada",
  person_id: "P25",
  enabled: true,
  is_primary: false,
  department: {
    id: 2,
    dept_id: "product",
    name: "Product",
    status: "active",
    path: "Root / Product",
  },
};
const department = {
  id: 2,
  dept_id: "product",
  name: "Product",
  status: "active",
  parent_path: "Root",
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  vi.clearAllMocks();
  mocks.search.mockImplementation(async ({ kind }) => ({
    data: kind === "members" ? [member] : [department],
    total: 1,
  }));
});
afterEach(cleanup);

function panel(onSelectMember = vi.fn(async () => {})) {
  render(
    <OrganizationSearchPanel
      includeArchived={false}
      preferredDepartmentId={2}
      onSelectDepartment={vi.fn(async () => {})}
      onSelectMember={onSelectMember}
    >
      <div data-testid="tree">Original selected tree</div>
    </OrganizationSearchPanel>
  );
  return screen.getByRole("combobox");
}

describe("organization name search", () => {
  it("loads both groups and clears only after a successful member location", async () => {
    let finish: () => void = () => {};
    const locate = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        })
    );
    const input = panel(locate);
    fireEvent.change(input, { target: { value: "Ada" } });
    await screen.findByText("Ada");
    expect(screen.getByText("Root")).toBeVisible();
    expect(
      screen.getByText(/Productbs:organization.secondarySuffix/)
    ).toBeVisible();
    expect(screen.getByText("P25")).toBeVisible();
    expect(screen.getByTestId("tree")).toBeVisible();
    fireEvent.click(screen.getByRole("option", { name: /Ada/ }));
    expect(input).toHaveValue("Ada");
    expect(input).not.toBeDisabled();
    expect(locate).toHaveBeenCalledWith(member);
    await act(async () => finish());
    expect(input).toHaveValue("");
    expect(screen.getByTestId("tree")).toBeVisible();
  });

  it("retains the result and keyword after a location failure", async () => {
    const failure = new Error("Membership changed");
    const input = panel(
      vi.fn(async () => {
        throw failure;
      })
    );
    fireEvent.change(input, { target: { value: "Ada" } });
    await screen.findByText("Ada");
    fireEvent.click(screen.getByRole("option", { name: /Ada/ }));
    await waitFor(() => expect(mocks.error).toHaveBeenCalledWith(failure));
    expect(input).toHaveValue("Ada");
    expect(screen.getByText("Ada")).toBeVisible();
  });

  it("suppresses both searches during IME composition and restores the original tree on clear", async () => {
    const input = panel();
    fireEvent.compositionStart(input);
    fireEvent.change(input, { target: { value: "Ada" } });
    await new Promise((resolve) => setTimeout(resolve, 350));
    expect(mocks.search).not.toHaveBeenCalled();
    expect(screen.queryByText("bs:organization.noResults")).not.toBeInTheDocument();
    fireEvent.compositionEnd(input, { data: "Ada" });
    await screen.findByText("Ada");
    expect(mocks.search).toHaveBeenCalledTimes(2);
    fireEvent.change(input, { target: { value: "" } });
    expect(screen.getByTestId("tree")).toBeVisible();
    expect(screen.queryByText("Ada")).not.toBeInTheDocument();
  });

  it("ignores an older query response for both result groups", async () => {
    const pending: Array<
      (value: { data: (typeof department)[]; total: number }) => void
    > = [];
    mocks.search.mockImplementation(({ keyword, kind }) =>
      keyword === "Old"
        ? new Promise((resolve) => pending.push(resolve))
        : Promise.resolve({
            data:
              kind === "departments" ? [{ ...department, name: "New" }] : [],
            total: kind === "departments" ? 1 : 0,
          })
    );
    const input = panel();
    fireEvent.change(input, { target: { value: "Old" } });
    await waitFor(() => expect(pending).toHaveLength(2));
    fireEvent.change(input, { target: { value: "New" } });
    await screen.findByText("New");
    await act(async () => {
      pending.forEach((resolve) =>
        resolve({ data: [{ ...department, name: "Old" }], total: 1 })
      );
    });
    expect(screen.getByText("New")).toBeVisible();
    expect(screen.queryByText("Old")).not.toBeInTheDocument();
  });

  it("shows nickname, account and department on every member row", async () => {
    mocks.search.mockImplementation(async ({ kind }) => ({
      data:
        kind === "members"
          ? [
              { ...member, user_id: 1, user_name: "Lu Li", person_id: "line" },
              { ...member, user_id: 2, user_name: "online", person_id: "online" },
              { ...member, user_id: 3, user_name: "Linezar", person_id: null },
              { ...member, user_id: 4, user_name: "Line", person_id: "P4" },
              { ...member, user_id: 5, user_name: "Line", person_id: "online5" },
            ]
          : [],
      total: kind === "members" ? 5 : 0,
    }));
    fireEvent.change(panel(), { target: { value: "line" } });
    const rows = await screen.findAllByRole("option");
    const expected = [
      ["Lu Li", "line"],
      ["online", "online"],
      ["Linezar", null],
      ["Line", "P4"],
      ["Line", "online5"],
    ];
    expect(rows).toHaveLength(expected.length);
    rows.forEach((row, index) => {
      const [name, account] = expected[index];
      const [first, second] = row.children;
      expect(first).toHaveTextContent(`${name}Productbs:organization.secondarySuffix`);
      expect(second).toHaveTextContent(
        account ? `bs:accountIdentity.account${account}` : "bs:accountIdentity.noAccount"
      );
    });
    expect(rows.map((row) => [...row.querySelectorAll(".text-blue-500")].map((hit) => hit.textContent))).toEqual([
      ["line"], ["line", "line"], ["Line"], ["Line"], ["Line", "line"],
    ]);
    expect(screen.queryByRole("group", { name: "bs:organization.departments" })).toBeNull();
  });

  it("reserves room for departments and expands members in keyboard order without refetching", async () => {
    const people = Array.from({ length: 8 }, (_, i) => ({ ...member, user_id: i, person_id: `P${i}` }));
    mocks.search.mockImplementation(async ({ kind }) =>
      kind === "members" ? { data: people, total: people.length } : { data: [department], total: 1 }
    );
    const locate = vi.fn(async () => {});
    const input = panel(locate);
    fireEvent.change(input, { target: { value: "P" } });
    const expand = await screen.findByRole("option", { name: "bs:organization.expandMembers" });
    expect(screen.getAllByRole("option")).toHaveLength(7);
    expect(screen.getByText("Root")).toBeVisible();
    for (let i = 0; i < 5; i++) fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(expand).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getAllByRole("option")).toHaveLength(9);
    expect(screen.getAllByRole("option")[5]).toHaveAttribute("aria-selected", "true");
    expect(mocks.search).toHaveBeenCalledTimes(2);
    await act(async () => void fireEvent.keyDown(input, { key: "Enter" }));
    expect(locate).toHaveBeenCalledWith(people[5]);
  });

  it("keeps pagination after expanding and restores the preview on a new search", async () => {
    const people = Array.from({ length: 21 }, (_, i) => ({ ...member, user_id: i, person_id: `P${i}` }));
    mocks.search.mockImplementation(async ({ kind, page }) =>
      kind === "members"
        ? { data: page === 1 ? people.slice(0, 20) : people.slice(20), total: people.length }
        : { data: [department], total: 1 }
    );
    const input = panel();
    fireEvent.change(input, { target: { value: "A" } });
    const group = await screen.findByRole("group", { name: "bs:organization.members" });
    const results = within(group);
    expect(results.getAllByRole("option")).toHaveLength(6);
    fireEvent.click(results.getByText("bs:organization.loadMore"));
    expect(results.getByText("P19")).toBeVisible();
    fireEvent.click(results.getByText("bs:organization.loadMore"));
    expect(await results.findByText("P20")).toBeVisible();
    fireEvent.change(input, { target: { value: "Ad" } });
    await waitFor(() => expect(mocks.search).toHaveBeenCalledTimes(5));
    expect(results.getAllByRole("option")).toHaveLength(6);
  });

  it("keeps previous rows while refining and ignores Enter until new rows arrive", async () => {
    const locate = vi.fn(async () => {});
    const input = panel(locate);
    fireEvent.change(input, { target: { value: "Ad" } });
    await screen.findByText("P25");
    const finish: Array<() => void> = [];
    mocks.search.mockImplementation(
      ({ kind }) =>
        new Promise((resolve) =>
          finish.push(() =>
            resolve({
              data: kind === "members" ? [{ ...member, user_id: 26, person_id: "P26" }] : [],
              total: kind === "members" ? 1 : 0,
            })
          )
        )
    );
    fireEvent.change(input, { target: { value: "Ada" } });
    expect(screen.getByText("P25")).toBeVisible();
    await waitFor(() => expect(finish).toHaveLength(2));
    fireEvent.keyDown(input, { key: "Enter" });
    expect(locate).not.toHaveBeenCalled();
    await act(async () => finish.forEach((resolve) => resolve()));
    expect(screen.queryByText("P25")).not.toBeInTheDocument();
    await act(async () => void fireEvent.keyDown(input, { key: "Enter" }));
    expect(locate).toHaveBeenCalledWith(expect.objectContaining({ user_id: 26 }));
  });

  it("moves the highlight with arrow keys and clears with Escape", async () => {
    const input = panel();
    fireEvent.change(input, { target: { value: "Ada" } });
    await screen.findByText("P25");
    const [first, second] = screen.getAllByRole("option");
    expect(input).toHaveAttribute("aria-activedescendant", first.id);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-activedescendant", second.id);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(second).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(input, { key: "Escape" });
    expect(input).toHaveValue("");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("collapses on an outside press, keeps the keyword and reopens from the box", async () => {
    const input = panel();
    fireEvent.change(input, { target: { value: "Ada" } });
    await screen.findByText("P25");
    await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    fireEvent.pointerDown(screen.getByTestId("tree"));
    fireEvent.click(screen.getByTestId("tree"));
    await waitFor(() => expect(screen.queryByRole("listbox")).not.toBeInTheDocument());
    expect(input).toHaveValue("Ada");
    fireEvent.click(input);
    expect(screen.getByRole("listbox")).toBeVisible();
  });

  it("shows one empty message when neither group matches", async () => {
    mocks.search.mockResolvedValue({ data: [], total: 0 });
    fireEvent.change(panel(), { target: { value: "zzz" } });
    expect(await screen.findAllByText("bs:organization.noResults")).toHaveLength(1);
  });
});
