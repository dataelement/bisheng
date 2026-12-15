import { lazy } from "react";
import { useLocation, useParams } from "react-router-dom";
import { readDesktopSettingsSection } from "~/pages/settings/desktopSettings";
import { useNotificationCount } from "~/hooks/useNotificationCount";

const SettingsPage = lazy(() => import("~/pages/settings/SettingsPage"));
const DesktopSettingsPane = lazy(() =>
  import("~/pages/settings/sections/DesktopSettingsPane").then((module) => ({
    default: module.DesktopSettingsPane,
  })),
);

/** Select the native content before loading web navigation and badge polling. */
export function SettingsRoute() {
  const { section } = useParams();
  const { search, key } = useLocation();
  const desktop = readDesktopSettingsSection(section, search);
  const { refreshCount } = useNotificationCount({ poll: false });
  return desktop ? (
    <DesktopSettingsPane key={key} section={desktop} onCountsChanged={refreshCount} />
  ) : <SettingsPage />;
}
