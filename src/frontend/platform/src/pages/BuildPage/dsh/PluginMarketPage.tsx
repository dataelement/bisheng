import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Button, Input, notification, Pagination, Segmented } from '@bisheng/ui';
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog";
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { hasResourceAction, useResourceActions } from "@/components/bs-comp/permission/useResourceActions";


import { userContext } from "@/contexts/userContext";
import type { MarketImport, MarketPage, MarketPlugin, MarketPluginRow, MarketPreview } from "@/controllers/API/dshMarket";
import { useSearchParams } from "react-router-dom";
import { OriginCell, StatusCell } from "./MarketOriginCells";
import {
  deleteMarketPlugin,
  getMarketContext,
  getMarketPlugin,
  importMarketBundle,
  listMarketImports,
  listMarketPlugins,
  previewMarketBundle,
  resumeMarketImport,
} from "@/controllers/API/dshMarket";
import { canManagePluginWorkbench } from "./permissions";
import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import { InstallPolicySettings } from "./InstallPolicySettings";
import { MarketArtifactDownload } from "./MarketArtifactDownload";
import { WorkbenchMarketSection } from "./WorkbenchMarketSection";

const MAX_UPLOAD = 512 * 1024 * 1024;

interface PluginMarketPageProps {
  toolbarTarget?: HTMLDivElement | null;
}

export function PluginMarketPage({ toolbarTarget }: PluginMarketPageProps) {
  const { user } = useContext(userContext);
  const { t } = useTranslation("dshMarket");
  const [viewRevision, setViewRevision] = useState(0);
  useEffect(() => {
    // A management-view switch does not change the login tenant. Retire the
    // active pane's requests and dialogs even when the host keeps this page mounted.
    const reset = () => setViewRevision(value => value + 1);
    window.addEventListener("bisheng:management-scope-changed", reset);
    return () => window.removeEventListener("bisheng:management-scope-changed", reset);
  }, []);
  if (!canManagePluginWorkbench(user)) return <div className="p-8">{t("forbidden")}</div>;
  return <PluginMarketContent key={`${user.user_id}:${user.tenant_id}`} toolbarTarget={toolbarTarget} viewRevision={viewRevision} />;
}

interface PluginMarketContentProps extends PluginMarketPageProps {
  viewRevision: number;
}

function PluginMarketContent({ toolbarTarget, viewRevision }: PluginMarketContentProps) {
  const { t } = useTranslation("dshMarket");
  // The section rides the query string so the cloud workbench detail page can send
  // the user back to the workbench table (F007).
  const [searchParams, setSearchParams] = useSearchParams();
  const section = searchParams.get("section") === "workbenches" ? "workbenches" : "plugins";
  const setSection = (value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value === "workbenches") next.set("section", value); else next.delete("section");
    setSearchParams(next, { replace: true });
  };
  const selector = (
    <Segmented
      aria-label={t("marketSections")}
      value={section}
      onChange={setSection}
      options={[
        { value: "plugins", label: t("pluginSection") },
        { value: "workbenches", label: t("workbenchSection") },
      ]}
    />
  );

  return (
    <div className="h-full overflow-auto px-2 pb-4">
      {toolbarTarget ? createPortal(selector, toolbarTarget) : toolbarTarget === undefined ? selector : null}
      {section === "plugins" ? <TenantPluginMarket key={viewRevision} /> : <WorkbenchMarketSection key={viewRevision} />}
    </div>
  );
}

function TenantPluginMarket() {
  const { t } = useTranslation(["dshMarket", "permission"]);
  const paginationLocale = usePaginationLocale();
  const [tenant, setTenant] = useState<number | null>(null);
  const [installPolicyEditable, setInstallPolicyEditable] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<MarketPage<MarketPluginRow> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [detail, setDetail] = useState<MarketPlugin | null>(null);
  const [imports, setImports] = useState<MarketImport[]>([]);
  const [busy, setBusy] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [preview, setPreview] = useState<MarketPreview | null>(null);
  const [checking, setChecking] = useState(false);
  const [previewError, setPreviewError] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [permissionTarget, setPermissionTarget] = useState<MarketPlugin | null>(null);
  const upload = useRef<AbortController | null>(null);
  const canManage = data !== null && !data.read_only;
  // Who may see each enterprise plugin is set per plugin (F022); a menu holder's
  // buttons follow the item's manager / owner actions (F003).
  const { actions } = useResourceActions(
    "dsh_market_plugin",
    (data?.data ?? []).map((plugin) => plugin.id),
    ["manage_permission", "delete"],
  );
  const can = (id: string, action: string) => canManage && (isAdmin || hasResourceAction(actions, id, action));

  useEffect(() => {
    if (tenant !== null) return;
    let active = true;
    getMarketContext()
      .then((value) => {
        if (!active) return;
        setTenant(value.tenant_id);
        setInstallPolicyEditable(value.install_policy_editable === true);
        setIsAdmin(value.is_admin === true);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [tenant, refresh]);
  const reload = useCallback(() => setRefresh((v) => v + 1), []);
  useEffect(() => {
    if (tenant === null) return;
    const controller = new AbortController();
    setLoading(true);
    setError(false);
    listMarketPlugins({ page }, tenant, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (page > 1 && result.data.length === 0) setPage(Math.max(1, Math.ceil(result.total / 20)));
        setData(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [page, tenant, refresh]);
  useEffect(() => {
    if (tenant === null || !canManage) return;
    let active = true;
    listMarketImports(tenant)
      .then((jobs) => {
        if (active) setImports(jobs);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [tenant, refresh, canManage]);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      upload.current?.abort();
    };
  }, []);

  useEffect(() => {
    setPreview(null);
    setPreviewError(false);
    if (!uploadOpen || !file || tenant === null) {
      setChecking(false);
      return;
    }
    if (!/\.(?:zip|tgz|tar\.gz)$/i.test(file.name) || file.size > MAX_UPLOAD) {
      setPreviewError(true);
      setChecking(false);
      return;
    }
    const controller = new AbortController();
    setChecking(true);
    previewMarketBundle(file, tenant, controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setPreview(value);
      })
      .catch(() => {
        if (!controller.signal.aborted) setPreviewError(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setChecking(false);
      });
    return () => controller.abort();
  }, [file, tenant, uploadOpen]);

  async function openDetail(id: string) {
    try {
      const result = await getMarketPlugin(id, tenant!);
      if (mounted.current) setDetail(result);
    } catch {
      if (mounted.current) setError(true);
    }
  }

  function remove(selected: MarketPlugin) {
    bsConfirm({
      title: t("delete"),
      desc: t("deleteConfirm", { name: selected.display_name }),
      okTxt: t("delete"),
      canelTxt: t("cancel"),
      onOk: async (close: () => void) => {
        if (!mounted.current) return;
        setBusy(true);
        try {
          await deleteMarketPlugin(selected);
          if (mounted.current) {
            setDetail((value) => (value?.id === selected.id ? null : value));
            notification.open({ title: String(t("deleted") ?? ''), description: String("") });
            reload();
          }
          close();
        } catch {
          if (mounted.current) setError(true);
        } finally {
          if (mounted.current) setBusy(false);
        }
      },
    });
  }

  async function uploadFile() {
    if (!file || tenant === null || !preview?.allowed || checking) return;
    if (!/\.(?:zip|tgz|tar\.gz)$/i.test(file.name) || file.size > MAX_UPLOAD) {
      notification.open({ type: "error", title: String(t("invalidFile") ?? ''), description: String("") });
      return;
    }
    const controller = new AbortController();
    upload.current = controller;
    setBusy(true);
    setProgress(0);
    try {
      const task = await importMarketBundle(file, tenant, controller.signal, setProgress);
      if (task.status === "failed")
        notification.open({ type: "error", title: String(t("validationFailed") ?? ''), description: String(task.error === "lower_version"
              ? t("lowerVersion")
              : task.error === "version_conflict"
                ? t("versionConflict")
                : task.error ?? '') });
      else {
        notification.open({ title: String(t(task.review_state === "pending" ? "submittedForReview" : "imported") ?? ''), description: String("") });
        setUploadOpen(false);
        setFile(null);
      }
    } catch {
      if (!controller.signal.aborted) setError(true);
    } finally {
      setBusy(false);
      setProgress(null);
      reload();
    }
  }

  return (
    <main className="space-y-6 pt-6">
      <header className="flex items-start justify-between gap-6">
        <div className="space-y-3">
          <h1 className="text-xl font-semibold">{t("title")}</h1>
          <p className="text-muted-foreground">{t("intro")}</p>
        </div>
        {canManage && <Button className="shrink-0" disabled={busy} onClick={() => setUploadOpen(true)}>
          {t("import")}
        </Button>}
      </header>
      {canManage && installPolicyEditable && tenant !== null && (
        <InstallPolicySettings tenant={tenant} fields={["allow_third_party_plugins"]} />
      )}
      {data?.read_only && <p className="text-sm text-muted-foreground">{t("readOnlyHint")}</p>}
      {error && (
        <div role="alert" className="text-red-600 flex items-center gap-3">
          {t("loadFailed")}
          <Button variant="outlined" onClick={reload} color="default">
            {t("retry")}
          </Button>
        </div>
      )}
      {loading || (!data && !error) ? (
        <LoadingState size="panel" label={t("loading")} />
      ) : (
        <div className="border rounded-lg overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="bg-muted">
              <tr>
                {["name", "version", "platform", "origin", "status", "updated", "actions"].map((key) => (
                  <th className="p-4" key={key}>
                    {t(key)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data?.data.map((plugin) => {
                const current = plugin.versions.find((v) => v.id === plugin.current_version_id);
                const shownVersion = current || plugin.versions[0];
                return (
                  <tr key={plugin.id} className="border-t">
                    <td className="p-4">
                      <strong>{plugin.display_name}</strong>
                      <p className="text-muted-foreground max-w-md">{plugin.description}</p>
                    </td>
                    <td className="p-4">{shownVersion?.version || "—"}</td>
                    <td className="p-4">{Object.keys(shownVersion?.manifest.targets || {}).join(", ")}</td>
                    <OriginCell row={plugin} />
                    <StatusCell row={plugin} />
                    <td className="p-4">{new Date(`${plugin.updated_at}Z`).toLocaleString()}</td>
                    <td className="p-4">
                      <div className="flex gap-2">
                        <Button variant="outlined" disabled={busy} onClick={() => void openDetail(plugin.id)} color="default">
                          {t("details")}
                        </Button>
                        {"revision" in plugin && can(plugin.id, "manage_permission") && (
                          <Button variant="outlined" disabled={busy} onClick={() => setPermissionTarget(plugin)} color="default">
                            {t("permission:dialog.tabGrant")}
                          </Button>
                        )}
                        {"revision" in plugin && can(plugin.id, "delete") && (
                          <Button variant="outlined" color="danger" disabled={busy} onClick={() => remove(plugin)}>
                            {t("delete")}
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {data?.data.length === 0 && <p className="p-10 text-center text-muted-foreground">{t("empty")}</p>}
        </div>
      )}
      <Pagination
        locale={paginationLocale}
        current={page}
        pageSize={20}
        total={data?.total ?? 0}
        showTotal
        disabled={loading}
        onChange={(nextPage) => setPage(nextPage)}
      />
      {canManage && imports.some((job) => job.status === "validating" || job.status === "failed") && (
        <section className="border rounded-lg p-4 space-y-3">
          <h2 className="font-semibold">{t("imports")}</h2>
          {imports
            .filter((job) => job.status === "validating" || job.status === "failed")
            .map((job) => (
              <div key={job.id} className="flex gap-3 items-center text-sm">
                <span>{new Date(`${job.created_at}Z`).toLocaleString()}</span>
                <span>{t(job.status)}</span>
                <span>{job.error}</span>
                {job.status === "validating" && (
                  <Button variant="outlined" disabled={busy} onClick={async () => {
                      setBusy(true);
                      try {
                        await resumeMarketImport(job.id, tenant!);
                        reload();
                      } catch {
                        setError(true);
                      } finally {
                        setBusy(false);
                      }
                    }} color="default">
                    {t("resume")}
                  </Button>
                )}
              </div>
            ))}
        </section>
      )}
      <Dialog
        open={canManage && uploadOpen}
        onOpenChange={(open) => {
          if (!busy) setUploadOpen(open);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("import")}</DialogTitle>
            <DialogDescription>{isAdmin ? t("uploadHint") : `${t("uploadHint")} ${t("employeeImportHint")}`}</DialogDescription>
          </DialogHeader>
          <Input type="file" accept=".zip,.tgz,.tar.gz,application/zip,application/gzip" disabled={busy} aria-label={t("import")} onChange={(e) => {
              setPreview(null);
              setFile(e.target.files?.[0] || null);
            }} />
          <p className="text-xs leading-5 text-muted-foreground">{t("bundleHelp")}</p>
          {checking && <LoadingState branded={false} label={t("previewing")} />}
          {previewError && (
            <p role="alert" className="text-sm text-red-600">
              {t("previewFailed")}
            </p>
          )}
          {preview && (
            <div className="rounded-md border p-3 space-y-2 text-sm">
              <p className="font-medium">{preview.display_name}</p>
              <p>
                {preview.current_version || t("newPlugin")} → {preview.incoming_version}
              </p>
              <p className={preview.allowed ? "text-muted-foreground" : "text-red-600"}>
                {t(
                  preview.reason === "lower_version"
                    ? "lowerVersion"
                    : preview.reason === "version_conflict"
                      ? "versionConflict"
                      : preview.allowed && preview.overwrite
                        ? "overwriteVersion"
                        : preview.duplicate
                        ? "duplicateVersion"
                        : "versionReady",
                )}
              </p>
            </div>
          )}
          {file && (
            <p>
              {file.name} · {(file.size / 1048576).toFixed(1)} MiB
            </p>
          )}
          {progress !== null && <p role="status">{progress < 100 ? `${progress}%` : t("validating")}</p>}
          <div className="flex gap-3 justify-end">
            <Button variant="outlined" onClick={() => {
                upload.current?.abort();
                if (!busy) setUploadOpen(false);
              }} color="default">
              {t("cancel")}
            </Button>
            <Button disabled={!file || busy || checking || !preview?.allowed} onClick={() => void uploadFile()}>
              {isAdmin ? t("import") : t("submitForReview")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
      <Dialog
        open={Boolean(detail)}
        onOpenChange={(open) => {
          if (!open && !busy) setDetail(null);
        }}
      >
        <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto">
          {detail && (
            <>
              <DialogHeader>
                <DialogTitle>{detail.display_name}</DialogTitle>
                <DialogDescription>{detail.description}</DialogDescription>
              </DialogHeader>
              <h2 className="font-semibold">{t("versions")}</h2>
              {detail.versions.map((version) => (
                <section key={version.id} className="border rounded-md p-4 space-y-2">
                  <strong>{version.version}</strong>
                  <p>
                    {t("publisher")}: {version.manifest.plugin.publisher} · {t("license")}:{" "}
                    {version.manifest.plugin.license}
                  </p>
                  <p>
                    {t("platform")}: {Object.keys(version.manifest.targets).join(", ")} · Desktop ≥{" "}
                    {version.manifest.plugin.desktop_min}
                  </p>
                  <p>
                    {t("permissions")}: {version.manifest.plugin.permissions.join(", ") || "—"}
                  </p>
                  <p className="break-all">
                    {t("services")}: {version.manifest.plugin.services.join(", ") || "—"}
                  </p>
                  <p className="whitespace-pre-wrap">{version.manifest.plugin.changelog}</p>
                  <p className="text-xs break-all">SHA-256: {version.digest}</p>
                  {tenant !== null && !detail.disabled && detail.current_version_id === version.id &&
                    <MarketArtifactDownload resource="plugins" id={detail.id} versionId={version.id} tenant={tenant} />}
                </section>
              ))}
            </>
          )}
        </DialogContent>
      </Dialog>
      {permissionTarget && (
        <PermissionDialog
          open
          onOpenChange={(open) => {
            if (!open) setPermissionTarget(null);
          }}
          resourceType="dsh_market_plugin"
          resourceId={permissionTarget.id}
          resourceName={permissionTarget.display_name}
          allowAllMembers
        />
      )}
    </main>
  );
}
