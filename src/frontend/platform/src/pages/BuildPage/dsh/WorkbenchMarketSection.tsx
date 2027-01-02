import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Button, notification, Pagination, Segmented } from "@bisheng/ui";
import { useNavigate } from "react-router-dom";
import { OriginCell, StatusCell } from "./MarketOriginCells";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { hasResourceAction, useResourceActions } from "@/components/bs-comp/permission/useResourceActions";
import { showApiError } from "@/controllers/request";
import { getMarketContext, type MarketPage } from "@/controllers/API/dshMarket";
import {
    deleteMarketWorkbench, getMarketWorkbench, listMarketWorkbenches, listWorkbenchImports,
    resumeWorkbenchImport, transitionMarketWorkbench,
} from "@/controllers/API/dshWorkbenches";
import type { MarketWorkbench, MarketWorkbenchDetail, MarketWorkbenchRow, WorkbenchImport } from "@/controllers/API/dshWorkbenches";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { InstallPolicySettings } from "./InstallPolicySettings";
import { WorkbenchImportDialog } from "./WorkbenchImportDialog";
import { MarketArtifactDownload } from "./MarketArtifactDownload";

export function WorkbenchMarketSection() {
    const { t } = useTranslation(["dshMarket", "api_errors", "permission"]);
    const paginationLocale = usePaginationLocale();
    const [tenant, setTenant] = useState<number | null>(null);
    const [installPolicyEditable, setInstallPolicyEditable] = useState(false);
    const [isAdmin, setIsAdmin] = useState(false);
    const [page, setPage] = useState(1);
    // F007: the management table filters by where a workbench came from.
    const [source, setSource] = useState<"all" | "import" | "cloud">("all");
    const navigate = useNavigate();
    const [data, setData] = useState<MarketPage<MarketWorkbenchRow> | null>(null);
    const [imports, setImports] = useState<WorkbenchImport[]>([]);
    const [detail, setDetail] = useState<MarketWorkbenchDetail | null>(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(false);
    const [busy, setBusy] = useState(false);
    const [uploadOpen, setUploadOpen] = useState(false);
    const [refresh, setRefresh] = useState(0);
    const [permissionTarget, setPermissionTarget] = useState<MarketWorkbench | null>(null);
    // Who may see each enterprise workbench is set per workbench (F022).
    const { actions } = useResourceActions("dsh_market_workbench", (data?.data ?? []).map(row => row.id), ["manage_permission", "delete", "publish", "unpublish"]);
    // Administrators keep every button; a menu holder's follow the item's actions (F003).
    const can = (id: string, action: string) => canManage && (isAdmin || hasResourceAction(actions, id, action));
    const mounted = useRef(true);
    const deletion = useRef<AbortController | null>(null);
    const deleteLock = useRef(false);
    const detailRequest = useRef(0);
    const canManage = data !== null && !data.read_only;

    const reload = useCallback(() => setRefresh(value => value + 1), []);
    useEffect(() => {
        mounted.current = true;
        return () => { mounted.current = false; deletion.current?.abort(); };
    }, []);
    useEffect(() => {
        if (tenant !== null) return;
        let active = true;
        getMarketContext().then(value => {
            if (!active) return;
            setTenant(value.tenant_id);
            setInstallPolicyEditable(value.install_policy_editable === true);
            setIsAdmin(value.is_admin === true);
        })
            .catch(() => { if (active) setError(true); });
        return () => { active = false; };
    }, [tenant, refresh]);
    useEffect(() => {
        if (tenant === null) return;
        const controller = new AbortController();
        setLoading(true); setError(false);
        listMarketWorkbenches(tenant, page, controller.signal, source === "all" ? undefined : source).then(result => {
            if (controller.signal.aborted) return;
            if (page > 1 && result.data.length === 0) setPage(Math.max(1, Math.ceil(result.total / 20)));
            setData(result);
        }).catch(() => { if (!controller.signal.aborted) setError(true); })
            .finally(() => { if (!controller.signal.aborted) setLoading(false); });
        return () => controller.abort();
    }, [tenant, page, refresh, source]);
    useEffect(() => {
        if (tenant === null || !canManage) return;
        let active = true;
        listWorkbenchImports(tenant).then(result => { if (active) setImports(result); })
            .catch(() => { if (active) setError(true); });
        return () => { active = false; };
    }, [tenant, refresh, canManage]);
    async function handleTransition(row: MarketWorkbench) {
        if (tenant === null || busy) return;
        setBusy(true);
        try {
            await transitionMarketWorkbench(row.id, row.revision, row.disabled ? "enable" : "disable", tenant);
            reload();
        } catch (failure) {
            showApiError(failure);
        } finally {
            setBusy(false);
        }
    }

    async function openDetail(id: string) {
        const sequence = ++detailRequest.current;
        try {
            const result = await getMarketWorkbench(id, tenant!);
            if (mounted.current && sequence === detailRequest.current) setDetail(result);
        } catch { if (mounted.current && sequence === detailRequest.current) setError(true); }
    }

    function handleDelete(row: Pick<MarketWorkbench, "id" | "revision" | "display_name">) {
        if (tenant === null || deleteLock.current || busy) return;
        deleteLock.current = true;
        const controller = new AbortController();
        deletion.current = controller;
        let submitting = false;
        const active = () => mounted.current && !controller.signal.aborted;
        const release = () => { if (active()) { deleteLock.current = false; setBusy(false); } };
        bsConfirm({
            title: t("delete"), desc: t("workbenchDeleteConfirm", { name: row.display_name }),
            okTxt: t("delete"), canelTxt: t("cancel"), signal: controller.signal,
            onClose: () => { release(); controller.abort(); },
            onOk: async close => {
                if (!active() || submitting) return;
                submitting = true;
                setBusy(true);
                try {
                    await deleteMarketWorkbench(row.id, row.revision, tenant, controller.signal);
                    if (!active()) return;
                    detailRequest.current++;
                    setDetail(null);
                    notification.open({ title: t("workbenchDeleted"), description: "", type: "success" });
                    reload();
                    close();
                } catch (failure) {
                    if (active()) showApiError(failure);
                } finally { submitting = false; if (active()) setBusy(false); }
            },
        });
    }

    return <section className="space-y-6 pt-6">
        <header className="flex items-start justify-between gap-6">
            <div className="space-y-3"><h2 className="text-xl font-semibold">{t("workbenchTitle")}</h2>
                <p className="text-muted-foreground">{t("workbenchIntro")}</p></div>
            {canManage && <Button className="shrink-0" disabled={busy} onClick={() => setUploadOpen(true)}>
                {t("workbenchImport")}
            </Button>}
        </header>
        {canManage && installPolicyEditable && tenant !== null && (
            <InstallPolicySettings tenant={tenant} fields={["allow_third_party_workbenches"]} />
        )}
        {data?.read_only && <p className="text-sm text-muted-foreground">{t("readOnlyHint")}</p>}
        {error && <div role="alert" className="text-red-600 flex items-center gap-3">{t("loadFailed")}
            <Button variant="outlined" color="default" onClick={reload}>{t("retry")}</Button></div>}
        {canManage && <Segmented aria-label={t("origin")} value={source} onChange={value => { setSource(value as typeof source); setPage(1); }}
            options={[{ value: "all", label: t("originAll") }, { value: "import", label: t("originFilterImport") }, { value: "cloud", label: t("originFilterCloud") }]} />}
        {loading || (!data && !error) ? <LoadingState size="panel" label={t("loading")} /> : <div className="border rounded-lg overflow-x-auto">
            <table className="w-full text-sm text-left"><thead className="bg-muted"><tr>
                {["workbenchName", "version", "origin", "status", "starCount", "downloadCount", "workbenchIdentity", "updated", "actions"].map(key =>
                    <th className="p-4" key={key}>{t(key)}</th>)}
            </tr></thead><tbody>{data?.data.map(row => <tr key={row.id} className="border-t">
                <td className="p-4"><strong>{row.display_name}</strong>
                    {"source" in row && row.source === "cloud" && <span className="ml-2 rounded bg-muted px-1.5 py-0.5 text-xs">{t("cloudTag")}</span>}
                    {"disabled" in row && row.disabled && <span className="ml-2 rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">{t("disabledTag")}</span>}
                    <p className="text-muted-foreground max-w-md">{row.description}</p></td>
                <td className="p-4">{row.current_version.version}</td>
                <OriginCell row={row} />
                <StatusCell row={row} />
                <td className="p-4 text-right tabular-nums">{row.star_count ?? "—"}</td>
                <td className="p-4 text-right tabular-nums">{row.download_count ?? "—"}</td>
                <td className="p-4">{row.workbench_key || row.legacy_id}</td>
                <td className="p-4">{new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(row.updated_at) ? row.updated_at : `${row.updated_at}Z`).toLocaleString()}</td>
                <td className="p-4"><div className="flex gap-2"><Button variant="outlined" color="default"
                    onClick={() => (canManage && "revision" in row && row.source === "cloud" ? navigate(`/build/plugins/workbenches/${row.id}`) : void openDetail(row.id))}>{t("details")}</Button>
                    {"revision" in row && can(row.id, "manage_permission") && <Button variant="outlined" color="default" disabled={busy}
                        onClick={() => setPermissionTarget(row)}>{t("permission:dialog.tabGrant")}</Button>}
                    {"revision" in row && row.source === "cloud" && can(row.id, row.disabled ? "publish" : "unpublish") && <Button variant="outlined" color="default" disabled={busy}
                        onClick={() => void handleTransition(row)}>{t(row.disabled ? "workbenchEnable" : "workbenchDisable")}</Button>}
                    {"revision" in row && can(row.id, "delete") && <Button variant="outlined" color="danger" disabled={busy} onClick={() => handleDelete(row)}>{t("delete")}</Button>}</div></td>
            </tr>)}</tbody></table>
            {data?.data.length === 0 && <p className="p-10 text-center text-muted-foreground">{t("workbenchEmpty")}</p>}
        </div>}
        <Pagination
            locale={paginationLocale}
            current={page}
            pageSize={20}
            total={data?.total ?? 0}
            showTotal
            disabled={loading}
            onChange={(nextPage) => setPage(nextPage)}
        />
        {canManage && imports.some(job => job.status !== "completed") && <section className="border rounded-lg p-4 space-y-3">
            <h3 className="font-semibold">{t("imports")}</h3>
            {imports.filter(job => job.status !== "completed").map(job => <div key={job.id} className="flex gap-3 items-center text-sm">
                <span>{new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(job.created_at) ? job.created_at : `${job.created_at}Z`).toLocaleString()}</span>
                <span>{t(job.status)}</span><span>{job.error_code}</span>
                <Button variant="outlined" color="default" disabled={busy} onClick={async () => {
                    setBusy(true);
                    try { await resumeWorkbenchImport(job.id, tenant!); reload(); }
                    catch { setError(true); }
                    finally { setBusy(false); }
                }}>{t("resume")}</Button>
            </div>)}</section>}
        {canManage && uploadOpen && tenant !== null && <WorkbenchImportDialog key={tenant} tenant={tenant} employee={!isAdmin}
            onClose={() => setUploadOpen(false)} onImported={reload} />}
        <Dialog open={Boolean(detail)} onOpenChange={open => { if (!open) setDetail(null); }}>
            <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto">
                {detail && <><DialogHeader><DialogTitle>{detail.display_name}</DialogTitle>
                    <DialogDescription>{detail.description}</DialogDescription></DialogHeader>
                    <div className="space-y-2 text-sm">
                        <p>{t("version")}: {detail.current_version.version}</p>
                        <p>{t("workbenchIdentity")}: {detail.workbench_key || detail.legacy_id}</p>
                        <p>{t("starCount")}: <span className="tabular-nums">{detail.star_count ?? "—"}</span></p>
                        <p>{t("downloadCount")}: <span className="tabular-nums">{detail.download_count ?? "—"}</span></p>
                        {detail.identity_kind === "legacy" && <p className="text-amber-600">{t("workbenchLegacy")}</p>}
                        <p>{t("workbenchStaticOnly")}</p>
                        <p>{t("workbenchPackageName")}: {detail.package_name}</p>
                        <p>{t("license")}: {detail.package_metadata.license || "—"}</p>
                        <p className="break-all">SHA-256: {detail.current_version.sha256}</p>
                        {tenant !== null && <MarketArtifactDownload resource="workbenches" id={detail.id}
                            versionId={detail.current_version.id} tenant={tenant} />}
                    </div></>}
            </DialogContent>
        </Dialog>
        {permissionTarget && <PermissionDialog open onOpenChange={open => { if (!open) setPermissionTarget(null); }}
            resourceType="dsh_market_workbench" resourceId={permissionTarget.id}
            resourceName={permissionTarget.display_name} allowAllMembers />}
    </section>;
}
