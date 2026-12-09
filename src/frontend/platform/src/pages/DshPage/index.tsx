import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { locationContext } from "@/contexts/locationContext";
import { userContext } from "@/contexts/userContext";
import { useDshBrowserConfig } from "@/hooks/useDshBrowserConfig";
import { Tabs } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
// TODO(bisheng-icons): Replace these fallbacks when credit, content moderation, and plugin icons are available.
import { Coins, Download, Plug, ShieldAlert } from "lucide-react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { lazy, Suspense, useContext, useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { DshManagement } from "@/pages/SystemPage/dsh";
import { DshContentSafetySettings } from "@/pages/SystemPage/dsh/DshContentSafetySettings";
import { DshTenantScope } from "@/pages/SystemPage/dsh/DshTenantScope";
import { PluginMarketPage } from "@/pages/BuildPage/dsh/PluginMarketPage";
import { ProblemLogDownload } from "./ProblemLogDownload";
import { DSH_SECTIONS, resolveDshSection, type DshSection } from "./sections";

const UsageAnalysisLive = lazy(async () => ({ default: (await import("./usage-analysis/UsageAnalysisLive")).UsageAnalysisLive }));

const SECTION_ICONS: Record<DshSection, ReactNode> = {
  credits: <Coins aria-hidden="true" />,
  "usage-analysis": <Outlined.Dashboard aria-hidden="true" />,
  "model-audit": <Outlined.FileSearch aria-hidden="true" />,
  "content-safety": <ShieldAlert aria-hidden="true" />,
  operations: <Outlined.History aria-hidden="true" />,
  access: <Outlined.DeviceDesktopExchange aria-hidden="true" />,
  plugins: <Plug aria-hidden="true" />,
  "problem-logs": <Download aria-hidden="true" />,
};

export function DshPage() {
  const { user } = useContext(userContext);
  const { appConfig } = useContext(locationContext);
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const { config, failed } = useDshBrowserConfig();
  const [marketToolbarTarget, setMarketToolbarTarget] = useState<HTMLDivElement | null>(null);
  const canManageDsh = user?.role === "admin" || !!user?.is_global_super || !!user?.is_child_admin;
  const canViewUsageAnalysis = user?.role === "admin" || user?.is_global_super === true;
  const canManageSafety = canManageDsh && appConfig.isPro === true;
  const creditBillingEnabled = config?.credit_billing_enabled ?? config?.enabled ?? true;
  const sections = DSH_SECTIONS.filter(({ value }) => {
    if (!creditBillingEnabled && value === "credits") {
      return false;
    }
    return (value !== "content-safety" || canManageSafety) && (value !== "usage-analysis" || canViewUsageAnalysis);
  });
  const section = resolveDshSection(
    location.search,
    sections.map(({ value }) => value satisfies DshSection),
  );

  const [safetyVisited, setSafetyVisited] = useState(section === "content-safety");
  useEffect(() => {
    if (
      !canManageSafety ||
      config?.management_enabled === false
    )
      setSafetyVisited(false);
    else if (section === "content-safety") setSafetyVisited(true);
  }, [section, canManageSafety, config?.management_enabled]);

  if (!canManageDsh) return <Navigate to="/403" replace />;
  const requestedTab = new URLSearchParams(location.search).get("tab");
  if (!canViewUsageAnalysis && (requestedTab === "usage-analysis" || requestedTab === "usage"))
    return <Navigate to="/403" replace />;
  if (
    appConfig.isPro === false &&
    new URLSearchParams(location.search).get("tab") === "content-safety"
  )
    return <Navigate to={`/dsh?tab=${section}`} replace />;
  return (
    <div className="flex h-full w-full flex-col px-2 pt-4">
      <div className="flex min-h-0 w-full flex-1 flex-col">
        {config?.management_enabled && (
          <div
            className="flex shrink-0 flex-wrap items-center justify-start gap-x-6 gap-y-3 pl-2 pr-6"
            data-dsh-header
          >
            <Tabs activeKey={section} onChange={(value) => navigate(`/dsh?tab=${value}`)}
              aria-label={t("dsh.title")} items={sections.map(({ value, labelKey }) => ({ key: value, label: t(labelKey), icon: SECTION_ICONS[value] }))}
              className="min-w-0 max-w-full self-start" />
            {section === "plugins" && <div ref={setMarketToolbarTarget} className="shrink-0" />}
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-hidden">
          {canManageSafety &&
            (section === "content-safety" || safetyVisited) && (
              <div
                hidden={section !== "content-safety"}
                className="h-full min-h-0 overflow-y-auto px-6 py-5"
              >
                {!config ? (
                  <p role={failed ? "alert" : "status"}>
                    {failed ? t("dsh.unavailable") : <LoadingState label={t("dsh.loading")} />}
                  </p>
                ) : !config.management_enabled ? (
                  <p>{t("dsh.managementUnavailable")}</p>
                ) : (
                  <DshContentSafetyTenantPanel
                    key={`${user?.user_id ?? "unknown"}:${user?.leaf_tenant_id ?? user?.tenant_id ?? "unknown"}:${!!user?.is_global_super}:${!!user?.is_child_admin}`}
                  />
                )}
              </div>
            )}
          {section !== "content-safety" &&
            (section === "plugins" ? (
              <PluginMarketPage toolbarTarget={marketToolbarTarget} />
            ) : section === "problem-logs" ? (
              <ProblemLogDownload />
            ) : section === "usage-analysis" ? (
              !config ? (
                failed ? <p role="alert">{t("dsh.unavailable")}</p> : <LoadingState label={t("dsh.loading")} />
              ) : !config.management_enabled ? (
                <p>{t("dsh.managementUnavailable")}</p>
              ) : (
                <Suspense fallback={<LoadingState label={t("dsh.loading")} />}>
                  <DshTenantScope>
                    {(tenantId) => <UsageAnalysisLive tenantId={tenantId} viewerId={String(user?.user_id)} />}
                  </DshTenantScope>
                </Suspense>
              )
            ) : (
              <DshManagement section={section} />
            ))}
        </div>
      </div>
    </div>
  );
}

function DshContentSafetyTenantPanel() {
  const { user } = useContext(userContext);
  const canConfigure = user?.role === "admin" || user?.is_global_super === true || user?.is_child_admin === true;
  return (
    <DshTenantScope>
      {(tenant) => <DshContentSafetySettings tenantId={tenant} canConfigure={canConfigure} />}
    </DshTenantScope>
  );
}

// Preserve the existing lazy route module's default export.
export default DshPage;
