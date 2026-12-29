import { beforeEach, expect, it, vi } from "vitest";
import { render, screen } from "@/test/test-utils";
import userEvent from "@testing-library/user-event";
import * as market from "@/controllers/API/dshMarket";
import * as workbenches from "@/controllers/API/dshWorkbenches";
import { useResourceActions } from "@/components/bs-comp/permission/useResourceActions";
import { WorkbenchMarketSection } from "./WorkbenchMarketSection";

vi.mock("@/components/bs-comp/permission/PermissionDialog", () => ({
    PermissionDialog: (props: { resourceType: string; resourceId: string; resourceName: string; allowAllMembers?: boolean }) => (
        <div data-testid="permission-dialog">{`${props.resourceType}|${props.resourceId}|${props.resourceName}|${String(props.allowAllMembers)}`}</div>
    ),
}));
vi.mock("@/components/bs-comp/permission/useResourceActions", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/components/bs-comp/permission/useResourceActions")>()),
    useResourceActions: vi.fn(),
}));
vi.mock("@/controllers/API/dshMarket", () => ({ getMarketContext: vi.fn() }));
vi.mock("@/controllers/API/dshWorkbenches", () => ({
    deleteMarketWorkbench: vi.fn(), getMarketWorkbench: vi.fn(), listMarketWorkbenches: vi.fn(),
    listWorkbenchImports: vi.fn(), resumeWorkbenchImport: vi.fn(), transitionMarketWorkbench: vi.fn(),
}));

const row = {
    id: "w".repeat(32), revision: 2, identity_kind: "legacy" as const, workbench_key: null, legacy_id: "mind",
    package_name: "mind-workbench", display_name: "Mind map", description: "", verification_level: "static" as const,
    current_version: { id: "v".repeat(32), version: "1.0.0" }, updated_at: "2026-11-16T00:00:00",
    star_count: 0, download_count: 12,
};

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(market.getMarketContext).mockResolvedValue({ tenant_id: 2 });
    vi.mocked(workbenches.listMarketWorkbenches).mockResolvedValue({ data: [row], total: 1 });
    vi.mocked(workbenches.listWorkbenchImports).mockResolvedValue([]);
    vi.mocked(useResourceActions).mockReturnValue({ actions: {}, loading: false });
});

it("opens the all-member permission dialog for a workbench the admin may manage", async () => {
    vi.mocked(useResourceActions).mockReturnValue({ actions: { [row.id]: ["manage_permission"] }, loading: false });
    const user = userEvent.setup();
    render(<WorkbenchMarketSection />);
    await user.click(await screen.findByRole("button", { name: "permission:dialog.tabGrant" }));
    expect(screen.getByTestId("permission-dialog")).toHaveTextContent(`dsh_market_workbench|${row.id}|Mind map|true`);
    expect(useResourceActions).toHaveBeenLastCalledWith(
        "dsh_market_workbench", [row.id], ["manage_permission", "delete", "publish", "unpublish"],
    );
});

it("offers disable / enable only on a cloud workbench with the matching action", async () => {
    const cloud = { ...row, source: "cloud" as const, disabled: false, cloud: { app_id: "app-1", slug: "bidread", state: "online" } };
    vi.mocked(workbenches.listMarketWorkbenches).mockResolvedValue({ data: [cloud], total: 1 });
    vi.mocked(useResourceActions).mockReturnValue({ actions: { [row.id]: ["publish"] }, loading: false });
    const { unmount } = render(<WorkbenchMarketSection />);
    expect(await screen.findByText("cloudTag")).toBeVisible();
    expect(screen.queryByRole("button", { name: "workbenchDisable" })).toBeNull();
    unmount();

    vi.mocked(useResourceActions).mockReturnValue({ actions: { [row.id]: ["unpublish"] }, loading: false });
    vi.mocked(workbenches.transitionMarketWorkbench).mockResolvedValue({ ...cloud, disabled: true, revision: 3 });
    const user = userEvent.setup();
    render(<WorkbenchMarketSection />);
    await user.click(await screen.findByRole("button", { name: "workbenchDisable" }));
    expect(workbenches.transitionMarketWorkbench).toHaveBeenCalledWith(row.id, 2, "disable", 2);
    expect(workbenches.listMarketWorkbenches).toHaveBeenCalledTimes(3);
});

it("shows the disabled tag and the enable entry for a disabled cloud workbench", async () => {
    const cloud = { ...row, source: "cloud" as const, disabled: true, cloud: { app_id: "app-1", slug: "bidread", state: "stopped" } };
    vi.mocked(workbenches.listMarketWorkbenches).mockResolvedValue({ data: [cloud], total: 1 });
    vi.mocked(useResourceActions).mockReturnValue({ actions: { [row.id]: ["publish"] }, loading: false });
    render(<WorkbenchMarketSection />);
    expect(await screen.findByText("disabledTag")).toBeVisible();
    expect(screen.getByRole("button", { name: "workbenchEnable" })).toBeVisible();
});

it("never offers disable / enable on an uploaded workbench", async () => {
    vi.mocked(market.getMarketContext).mockResolvedValue({ tenant_id: 2, is_admin: true, install_policy_editable: false });
    render(<WorkbenchMarketSection />);
    expect(await screen.findByText("Mind map")).toBeVisible();
    expect(screen.queryByRole("button", { name: "workbenchDisable" })).toBeNull();
    expect(screen.queryByText("cloudTag")).toBeNull();
});

it("hides the permission and delete entries without the item actions", async () => {
    render(<WorkbenchMarketSection />);
    expect(await screen.findByText("Mind map")).toBeVisible();
    expect(screen.queryByRole("button", { name: "permission:dialog.tabGrant" })).toBeNull();
    expect(screen.queryByRole("button", { name: "delete" })).toBeNull();
});

it("keeps every entry for an administrator", async () => {
    vi.mocked(market.getMarketContext).mockResolvedValue({ tenant_id: 2, is_admin: true, install_policy_editable: false });
    render(<WorkbenchMarketSection />);
    expect(await screen.findByText("Mind map")).toBeVisible();
    expect(screen.getByRole("button", { name: "permission:dialog.tabGrant" })).toBeVisible();
    expect(screen.getByRole("button", { name: "delete" })).toBeVisible();
});

it("shows origin and status, filters by source and opens the cloud detail page (F007)", async () => {
    const cloud = { ...row, source: "cloud" as const, publisher_user_id: 30, publisher_name: "zhangsan", disabled: true, cloud: { app_id: "app-1", slug: "bidread", state: "stopped" } };
    vi.mocked(market.getMarketContext).mockResolvedValue({ tenant_id: 2, is_admin: true, install_policy_editable: false });
    vi.mocked(workbenches.listMarketWorkbenches).mockResolvedValue({ data: [cloud, row], total: 2 });
    const user = userEvent.setup();
    render(<WorkbenchMarketSection />);
    expect(await screen.findByText("originPublished")).toBeVisible();
    expect(screen.getByText("originAdminImport")).toBeVisible();
    expect(screen.getByText("statusDisabled")).toBeVisible();
    expect(screen.getByText("statusOnline")).toBeVisible();
    expect(screen.getAllByText("12").length).toBe(2);
    expect(screen.getAllByText("0").length).toBeGreaterThan(0);
    expect(workbenches.listMarketWorkbenches).toHaveBeenLastCalledWith(2, 1, expect.anything(), undefined);
    await user.click(screen.getByText("originFilterCloud"));
    expect(workbenches.listMarketWorkbenches).toHaveBeenLastCalledWith(2, 1, expect.anything(), "cloud");
    await user.click(screen.getAllByRole("button", { name: "details" })[0]);
    expect(window.location.pathname).toBe(`/build/plugins/workbenches/${row.id}`);
    expect(workbenches.getMarketWorkbench).not.toHaveBeenCalled();
});
