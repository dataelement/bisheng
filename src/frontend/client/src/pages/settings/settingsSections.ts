import { Outlined } from "bisheng-icons";
import type { ComponentType } from "react";
import type { ApprovalCenterTab } from "~/api/approval";

/** Sections in two labeled groups: personal settings first, then approval + notifications. */
export type SettingsPageSection =
  | "my-tasks"
  | "my-requests"
  | "notifications"
  | "account"
  | "connections"
  | "ai-access"
  | "memory"
  | "desktop"
  | "general";

export interface SettingsNavItem {
  key: SettingsPageSection;
  labelKey: string;
  icon: ComponentType<{ className?: string }>;
  /** Stable hook for UI smoke scripts. */
  testId: string;
}

export interface SettingsNavGroup {
  /** Group caption above the items — same style as the home sidebar's date labels. */
  labelKey: string;
  items: SettingsNavItem[];
}

export const SETTINGS_NAV_GROUPS: SettingsNavGroup[] = [
  {
    labelKey: "com_settings_group_personal",
    items: [
      { key: "account", labelKey: "com_account_info_title", icon: Outlined.PeopleEdit, testId: "settings-nav-account" },
      { key: "connections", labelKey: "mcpConnections.title", icon: Outlined.PeopleSafe, testId: "settings-nav-connections" },
      { key: "ai-access", labelKey: "com_ai_access.title", icon: Outlined.Send, testId: "settings-nav-ai-access" },
      { key: "memory", labelKey: "memory.nav_title", icon: Outlined.Bulb, testId: "settings-nav-memory" },
      { key: "desktop", labelKey: "dsh_title", icon: Outlined.DeviceDesktopExchange, testId: "settings-nav-desktop" },
      { key: "general", labelKey: "com_settings_general", icon: Outlined.Setting, testId: "settings-nav-general" },
    ],
  },
  {
    labelKey: "com_settings_group_messages",
    items: [
      { key: "my-tasks", labelKey: "com_approval_my_approval", icon: Outlined.ApprovalTodo, testId: "settings-nav-my-tasks" },
      { key: "my-requests", labelKey: "com_approval_my_requests", icon: Outlined.ApprovalSubmitted, testId: "settings-nav-my-requests" },
      { key: "notifications", labelKey: "com_message_approval_notifications", icon: Outlined.Bell, testId: "settings-nav-notifications" },
    ],
  },
];

export const SETTINGS_NAV_ITEMS: SettingsNavItem[] = SETTINGS_NAV_GROUPS.flatMap(
  (group) => group.items,
);

export const DEFAULT_SETTINGS_SECTION: SettingsPageSection = "account";

export function isSettingsPageSection(value: unknown): value is SettingsPageSection {
  return SETTINGS_NAV_ITEMS.some((item) => item.key === value);
}

/** The two approval sections map onto the approval-center tabs the pane understands. */
export function approvalTabOf(section: SettingsPageSection): ApprovalCenterTab | null {
  if (section === "my-tasks") return "my_tasks";
  if (section === "my-requests") return "my_requests";
  return null;
}

/**
 * Where the DESKTOP avatar entry lands: whatever is actually waiting on the user
 * wins, otherwise the plain settings landing. Counts are already loaded at click
 * time, so this never flashes a wrong section. Mobile ignores this and always
 * lands on the /settings menu screen.
 */
export function settingsLandingPath(pendingApprovalCount: number, unreadCount: number): string {
  if (pendingApprovalCount > 0) return "/settings/my-tasks";
  if (unreadCount > 0) return "/settings/notifications";
  return `/settings/${DEFAULT_SETTINGS_SECTION}`;
}
