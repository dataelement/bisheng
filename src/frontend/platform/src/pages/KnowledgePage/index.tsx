import { Button, Segmented } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { Database } from "lucide-react";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useKnowledgePageScope } from "@/hooks/useKnowledgePageScope";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { KnowledgeScopeUnavailable } from "./components/KnowledgeScopeUnavailable";
import { DataSourcePage } from "@/pages/DataSourcePage";
import KnowledgeQa from "./KnowledgeQa";
import { KnowledgeSpaceWorkspace } from "./KnowledgeSpaceWorkspace";

const pageWindow = window as Window & { LibPage?: { type: string } };

export default function KnowledgePage() {
  const { t } = useTranslation("knowledge");
  const { id } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { scopes, isLoading, canManage, retry } = useKnowledgePageScope();
  const [headerTarget, setHeaderTarget] = useState<HTMLElement | null>(null);
  const [toolbarTarget, setToolbarTarget] = useState<HTMLDivElement | null>(
    null,
  );
  const [initialTab, setInitialTab] = useState(
    () => pageWindow.LibPage?.type || "file",
  );
  const [returnTo, setReturnTo] = useState<{ scope: string; path: string }>();
  const views = params.getAll("view");
  const requested =
    views.length === 0
      ? id === undefined
        ? initialTab
        : "file"
      : views.length === 1
        ? views[0]
        : "file";
  const activeKey =
    requested === "admin" && canManage
      ? "admin"
      : (requested === "qa" || requested === "source") && id === undefined
        ? requested
        : "file";
  useEffect(() => {
    setHeaderTarget(document.getElementById("knowledge-header-menu"));
    delete pageWindow.LibPage;
  }, []);
  const unavailable = isLoading ? (
    <LoadingState size="page" className="h-full" label={t("f118.loading_space")} />
  ) : (
    <KnowledgeScopeUnavailable
      action={<Button onClick={() => { void retry(); }}>{t("retry")}</Button>}
    />
  );
  const managing = activeKey === "admin";
  const scope = managing ? scopes?.admin : scopes?.ordinary;
  const scopeKey = JSON.stringify(scopes?.ordinary);
  const handleManage = () => {
    const path = location.pathname + location.search + location.hash;
    setReturnTo({ scope: scopeKey, path });
    setInitialTab("file");
    navigate("/filelib?view=admin");
  };
  const manageAction = canManage && activeKey === "file" ? (
    <Button variant="outlined" color="default" icon={<Outlined.Setting aria-hidden />} onClick={handleManage}>
      {t("f118.manage_spaces")}
    </Button>
  ) : null;
  // A direct link or a tenant change must not restore another scope's folder.
  const destination = returnTo && returnTo.scope === scopeKey ? returnTo.path : "/filelib";
  const workspace = scope ? (
    <KnowledgeSpaceWorkspace
      key={JSON.stringify(scope)}
      scope={scope}
      routeId={id}
      manageAction={manageAction}
      onBackToKnowledge={managing ? () => navigate(destination, { replace: true }) : undefined}
      active={activeKey !== "qa"}
    />
  ) : unavailable;
  return (
    <div className={`relative flex h-full w-full flex-col${activeKey === "qa" ? " px-2" : ""}`}>
      {headerTarget && createPortal(
        <Segmented
          size="large"
          className="rounded-full [&>span[aria-hidden]]:rounded-full"
          aria-label={t("menu.knowledge", { ns: "bs" })}
          value={managing ? "file" : activeKey}
          onChange={(key) => {
            setInitialTab("file");
            navigate(key === "file" ? "/filelib" : `/filelib?view=${key}`);
          }}
          options={[
            { value: "file", label: t("f118.spaces"), icon: <Outlined.Books aria-hidden /> },
            { value: "qa", label: t("lib.qaData", { ns: "bs" }), icon: <Outlined.BookOpenText aria-hidden /> },
            { value: "source", label: t("dataSources", { ns: "bs" }), icon: <Database aria-hidden /> },
          ]}
        />,
        headerTarget,
      )}
      {activeKey === "qa" && (
        <div className="mx-2 flex shrink-0 flex-wrap items-center justify-end gap-x-4 gap-y-2 pr-2 pt-4">
          <div ref={setToolbarTarget} className="min-w-0 empty:hidden" />
        </div>
      )}
      <div className="min-h-0 flex-1">
        {activeKey === "qa" ? (
          <KnowledgeQa toolbarTarget={toolbarTarget} />
        ) : activeKey === "source" ? (
          <DataSourcePage />
        ) : (
          workspace
        )}
      </div>
    </div>
  );
}
