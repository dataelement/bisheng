// @ts-strict-ignore
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { render, screen } from "@/test/test-utils";
import { locationContext } from "@/contexts/locationContext";
import { userContext } from "@/contexts/userContext";
import SystemPage from "@/pages/SystemPage";

beforeEach(() => vi.clearAllMocks());

// Stub the heavy children — we only assert which tab triggers render.
vi.mock("@/pages/SystemPage/components/Config", () => ({
  default: () => <div data-testid="config" />,
}));
vi.mock("@/pages/SystemPage/components/OrganizationAndMembers", () => ({
  default: () => <div data-testid="org" />,
}));
vi.mock("@/pages/SystemPage/components/OrgSync", () => ({
  default: () => <div data-testid="org-sync" />,
}));
vi.mock("@/pages/SystemPage/components/RolesAndPermissions", () => ({
  RolesAndPermissions: () => <div data-testid="roles" />,
}));
vi.mock("@/pages/SystemPage/theme", () => ({
  default: () => <div data-testid="theme" />,
}));
vi.mock("@/pages/SystemPage/components/UserGroup", () => ({
  default: () => <div data-testid="user-group" />,
}));
vi.mock("@/pages/SystemPage/components/Users", () => ({
  default: () => <div data-testid="legacy-users" />,
}));
vi.mock("@/pages/SystemPage/components/ServiceAccount", () => ({
  ServiceAccount: () => <div data-testid="service-accounts" />,
}));
vi.mock("@/pages/SystemPage/components/PersonalToken", () => ({
  PersonalToken: () => <div data-testid="personal-tokens" />,
}));
vi.mock("@/pages/SystemPage/components/ResourceTierTab", () => ({
  ResourceTierTab: () => <div data-testid="resource-tiers" />,
}));

type UserShape = Record<string, unknown>;

/** The Open API tabs need admin rights AND the deployment opt-in, so every case
 *  has to say which one it is exercising. Default true keeps the pre-existing
 *  role assertions about role, not about the switch. The resource-tier tab
 *  (F055 AC-45) has the same shape with the app-factory runtime switch. */
const renderWithUser = (
  user: UserShape,
  openApiManagementEnabled = true,
  appRuntimeEnabled = true,
  inviteCodeEnabled = true,
) => {
  const value = {
    user,
    setUser: () => {},
    contextOpen: false,
    setContextOpen: () => {},
  } as unknown as React.ContextType<typeof userContext>;
  const location = {
    appConfig: { openApiManagementEnabled, appRuntimeEnabled, inviteCodeEnabled },
  } as unknown as React.ContextType<typeof locationContext>;
  return render(
    <locationContext.Provider value={location}>
      <userContext.Provider value={value}>
        <SystemPage />
      </userContext.Provider>
    </locationContext.Provider> as ReactNode,
  );
};

const ORG = "system.orgAndMembers";
const ROLE = "system.roleAndPermissions";
const SYSCFG = "system.systemConfiguration";
const THEME = "system.appearanceSettings";
const INVITE = "system.inviteCode.tab";
const ORG_SYNC = "orgSync:title";
const USER_GROUP = "system.userGroupsM";
const LEGACY = "system.userManagement";
const SERVICE_ACCOUNT = "openApiManagement.serviceAccount.title";
const PERSONAL_TOKEN = "openApiManagement.personalToken.title";
const RESOURCE_TIER = "hostedApp.tierAdmin.title";

describe("SystemPage tab visibility (PRD §3.3)", () => {
  it("keeps DSH management out of system settings", () => {
    renderWithUser({ role: "admin", user_id: 1 });
    expect(screen.queryByRole("tab", { name: "dsh.title" })).toBeNull();
  });
  it("global super admin sees org/userGroup/role/orgSync/system/theme; legacy user table hidden", () => {
    renderWithUser({ role: "admin", user_id: 1 });
    expect(screen.getByRole("tab", { name: ORG })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: USER_GROUP })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: ROLE })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: ORG_SYNC })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: SYSCFG })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: THEME })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: INVITE })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: LEGACY })).toBeNull();
    expect(screen.getByRole("tab", { name: SERVICE_ACCOUNT })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: PERSONAL_TOKEN })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: RESOURCE_TIER })).toBeInTheDocument();
    expect(screen.getByRole("tablist")).toHaveClass("overflow-x-auto");
  });

  it("Child Admin sees org/role but NOT system config / theme / org sync (instance-level only)", () => {
    renderWithUser({ role: "user", is_child_admin: true, user_id: 2 });
    expect(screen.getByRole("tab", { name: ORG })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: ROLE })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: SYSCFG })).toBeNull();
    expect(screen.queryByRole("tab", { name: THEME })).toBeNull();
    expect(screen.queryByRole("tab", { name: INVITE })).toBeNull();
    expect(screen.queryByRole("tab", { name: ORG_SYNC })).toBeNull();
    expect(screen.queryByRole("tab", { name: LEGACY })).toBeNull();
    expect(screen.getByRole("tab", { name: SERVICE_ACCOUNT })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: PERSONAL_TOKEN })).toBeInTheDocument();
    // Tiers are platform-level (shared across tenants): a Child Admin never sees them (F055 AC-45).
    expect(screen.queryByRole("tab", { name: RESOURCE_TIER })).toBeNull();
  });

  it("hides the resource-tier tab from a global super admin when the app-factory runtime layer is not deployed", () => {
    renderWithUser({ role: "admin", user_id: 1 }, true, false);
    expect(screen.getByRole("tab", { name: SYSCFG })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: RESOURCE_TIER })).toBeNull();
  });

  it("hides the invite-code tab from a global super admin when the invite-code switch is off", () => {
    renderWithUser({ role: "admin", user_id: 1 }, true, true, false);
    expect(screen.queryByRole("tab", { name: INVITE })).toBeNull();
    expect(screen.getByRole("tab", { name: SYSCFG })).toBeInTheDocument();
  });

  it("hides the Open API tabs from a global super admin when the deployment has not opted in", () => {
    renderWithUser({ role: "admin", user_id: 1 }, false);
    // Everything the role earns is still there — only the F053 surface is gated.
    expect(screen.getByRole("tab", { name: ORG })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: ROLE })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: SERVICE_ACCOUNT })).toBeNull();
    expect(screen.queryByRole("tab", { name: PERSONAL_TOKEN })).toBeNull();
  });

  it("Department Admin sees org/role but NOT system config / theme / org sync", () => {
    renderWithUser({ role: "user", is_department_admin: true, user_id: 3 });
    expect(screen.getByRole("tab", { name: ORG })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: ROLE })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: SYSCFG })).toBeNull();
    expect(screen.queryByRole("tab", { name: THEME })).toBeNull();
    expect(screen.queryByRole("tab", { name: INVITE })).toBeNull();
    expect(screen.queryByRole("tab", { name: ORG_SYNC })).toBeNull();
    expect(screen.queryByRole("tab", { name: SERVICE_ACCOUNT })).toBeNull();
    expect(screen.queryByRole("tab", { name: PERSONAL_TOKEN })).toBeNull();
    expect(screen.queryByRole("tab", { name: RESOURCE_TIER })).toBeNull();
  });

  it("plain user sees neither org nor role; falls back to legacy user table", () => {
    renderWithUser({ role: "user", user_id: 4 });
    expect(screen.queryByRole("tab", { name: ORG })).toBeNull();
    expect(screen.queryByRole("tab", { name: ROLE })).toBeNull();
    expect(screen.queryByRole("tab", { name: SYSCFG })).toBeNull();
    expect(screen.queryByRole("tab", { name: THEME })).toBeNull();
    expect(screen.queryByRole("tab", { name: INVITE })).toBeNull();
    expect(screen.queryByRole("tab", { name: ORG_SYNC })).toBeNull();
    expect(screen.getByRole("tab", { name: LEGACY })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: SERVICE_ACCOUNT })).toBeNull();
    expect(screen.queryByRole("tab", { name: PERSONAL_TOKEN })).toBeNull();
  });

  it("user-group manager sees the user-group tab even without admin flags", () => {
    renderWithUser({ role: "user", can_manage_user_groups: true, user_id: 5 });
    expect(screen.getByRole("tab", { name: USER_GROUP })).toBeInTheDocument();
  });
});
