import { Button, Tabs, Tooltip } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useKnowledgePageScope } from "@/hooks/useKnowledgePageScope";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { KnowledgeScopeUnavailable } from "./components/KnowledgeScopeUnavailable";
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
      : requested === "qa" && id === undefined
        ? "qa"
        : "file";
  useEffect(() => {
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
  const workspace = scope ? (
    <KnowledgeSpaceWorkspace
      key={JSON.stringify(scope)}
      scope={scope}
      routeId={id}
      active={activeKey !== "qa"}
    />
  ) : unavailable;
  const scopeKey = JSON.stringify(scopes?.ordinary);
  const handleManage = () => {
    const path = activeKey === "qa" ? "/filelib?view=qa" : location.pathname + location.search + location.hash;
    setReturnTo({ scope: scopeKey, path });
    setInitialTab("file");
    navigate("/filelib?view=admin");
  };
  if (managing) {
    // A direct link or a tenant change must not restore another scope's folder.
    const destination = returnTo && returnTo.scope === scopeKey ? returnTo.path : "/filelib";
    return (
      <div className="flex h-full min-w-0 flex-col px-2 pt-4">
        <header className="mx-2 flex h-8 shrink-0 items-center gap-3">
          <Tooltip content={t("backToKnowledge")}>
            <Button
              variant="text"
              color="default"
              iconOnly
              aria-label={t("backToKnowledge")}
              onClick={() => navigate(destination, { replace: true })}
            >
              <Outlined.ArrowLeft aria-hidden />
            </Button>
          </Tooltip>
          <span aria-hidden className="h-3 w-px bg-border-base" />
          <h1 className="text-body font-medium text-text-1">{t("f118.manage_spaces")}</h1>
        </header>
        <div className="min-h-0 flex-1">{workspace}</div>
      </div>
    );
  }
  return (
    <div className="relative h-full w-full px-2 pt-4">
      <Tabs
        activeKey={activeKey}
        onChange={(key) => {
          setInitialTab("file");
          navigate(key === "file" ? "/filelib" : `/filelib?view=${key}`);
        }}
        extra={
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-x-4 gap-y-2 pr-2">
            <div ref={setToolbarTarget} className="min-w-0 empty:hidden" />
            {canManage && (
              <Button variant="outlined" color="default" icon={<Outlined.Setting aria-hidden />} onClick={handleManage}>
                {t("f118.manage_spaces")}
              </Button>
            )}
          </div>
        }
        className="flex h-full w-full flex-col [&>div:first-child]:mx-2 [&>div:first-child]:shrink-0 [&>div:first-child]:flex-wrap [&>div:first-child]:gap-y-2 [&>div:first-child>div:last-child]:max-w-full [&>[role=tabpanel]]:min-h-0 [&>[role=tabpanel]]:flex-1"
        items={[
          {
            key: "file",
            label: t("f118.spaces"),
            icon: <Outlined.Books aria-hidden="true" />,
            children: workspace,
          },
          {
            key: "qa",
            label: t("lib.qaData", { ns: "bs" }),
            icon: <Outlined.BookOpenText aria-hidden="true" />,
            children: <KnowledgeQa toolbarTarget={toolbarTarget} />,
          },
        ]}
      />
    </div>
  );
}
