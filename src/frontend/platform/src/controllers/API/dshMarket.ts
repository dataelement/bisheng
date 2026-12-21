import request from "@/controllers/request";

export interface MarketVersion {
    id: string;
    version: string;
    digest: string;
    manifest: {
        plugin: { name: string; display_name: string; description: string; publisher: string; license: string;
            desktop_min: string; permissions: string[]; services: string[]; changelog?: string };
        targets: Record<string, Record<string, string>>;
    };
}
export interface MarketPlugin {
    id: string; tenant_id: number; name: string; display_name: string; description: string;
    current_version_id: string | null; revision: number; disabled: boolean;
    updated_at: string; versions: MarketVersion[];
    /** F007: who imported it (null for administrator imports) and the review state (F005 column). */
    publisher_user_id?: number | null; publisher_name?: string | null;
    review_state?: "approved" | "pending" | "rejected";
}
export type MarketPluginRow = MarketPlugin | (
    Pick<MarketPlugin, "id" | "display_name" | "description" | "updated_at" | "current_version_id"> & {
        versions: (Pick<MarketVersion, "id" | "version"> & { manifest: Pick<MarketVersion["manifest"], "targets"> })[];
    }
);
export interface MarketPage<Row> { data: Row[]; total: number; read_only?: boolean }
export interface MarketImport {
    id: string; status: "validating" | "completed" | "pending" | "failed"; error: string; created_at: string;
    /** F008: an employee's completed import is pending review; administrators' land at once. */
    review_state?: "pending" | "approved"; resource_id?: string; review_instance_id?: number;
}
const tenantHeaders = (tenant: number) => ({ "x-dsh-market-tenant": String(tenant) });
const base = "/api/v1/dsh/market/admin";
export interface MarketInstallPolicy {
    tenant_id: number;
    allow_third_party_plugins: boolean;
    allow_third_party_workbenches: boolean;
}
type InstallPolicyField = "allow_third_party_plugins" | "allow_third_party_workbenches";
export const getMarketInstallPolicy = (tenant: number, signal?: AbortSignal) =>
    request.get<unknown, MarketInstallPolicy>(`${base}/install-policy`, { signal, headers: tenantHeaders(tenant) });
export const setMarketInstallPolicy = (tenant: number, field: InstallPolicyField, allowed: boolean) =>
    request.patch<unknown, MarketInstallPolicy>(`${base}/install-policy`, { field, allowed }, { headers: tenantHeaders(tenant) });
export const listMarketPlugins = (params: { page: number }, tenant: number, signal?: AbortSignal) =>
    request.get<unknown, MarketPage<MarketPluginRow>>(`${base}/plugins`, { params, signal, headers: tenantHeaders(tenant) });
export interface MarketContext {
    tenant_id: number;
    /** True for platform / tenant administrators; menu-only managers cannot change install policy. */
    install_policy_editable?: boolean;
    /** Administrators keep every management button; menu holders are gated per item by resource actions (F003). */
    is_admin?: boolean;
}
export const getMarketContext = () => request.get<unknown, MarketContext>(`${base}/context`);
export const getMarketPlugin = (id: string, tenant: number) => request.get<unknown, MarketPlugin>(`${base}/plugins/${id}`, { headers: tenantHeaders(tenant) });
export const downloadMarketArtifact = (
    resource: "plugins" | "workbenches", id: string, versionId: string, tenant: number, signal: AbortSignal,
) => request.get<unknown, Blob>(`${base}/${resource}/${encodeURIComponent(id)}/versions/${encodeURIComponent(versionId)}/artifact`, {
    responseType: "blob", headers: tenantHeaders(tenant), signal,
});
export const deleteMarketPlugin = (plugin: MarketPlugin) =>
    request.delete<unknown, { id: string; deleted: boolean }>(`${base}/plugins/${plugin.id}`, { params: { revision: plugin.revision }, headers: tenantHeaders(plugin.tenant_id) });
export const listMarketImports = (tenant: number) => request.get<unknown, MarketImport[]>(`${base}/imports`, { headers: tenantHeaders(tenant) });
export const resumeMarketImport = (id: string, tenant: number) => request.post<unknown, MarketImport>(`${base}/imports/${id}/resume`, {}, { headers: tenantHeaders(tenant) });
export const importMarketBundle = (file: File, tenant: number, signal: AbortSignal, onProgress: (percent: number) => void) => {
    const body = new FormData();
    body.append("file", file);
    return request.post<unknown, MarketImport>(`${base}/imports`, body, {
        signal, timeout: 300000, headers: tenantHeaders(tenant), onUploadProgress: (event) => onProgress(Math.round((event.loaded / (event.total || file.size)) * 100)),
    });
};

export interface MarketPreview {
    name: string; display_name: string; current_version: string | null; incoming_version: string;
    allowed: boolean; reason: string; duplicate: boolean; overwrite?: boolean;
}
export const previewMarketBundle = (file: File, tenant: number, signal: AbortSignal) => {
    const body = new FormData(); body.append("file", file);
    return request.post<unknown, MarketPreview>(`${base}/imports/preview`, body, {
        signal, timeout: 300000, headers: tenantHeaders(tenant),
    });
};
