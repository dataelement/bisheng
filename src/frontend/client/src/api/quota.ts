import request from "./request";

export interface EffectiveQuotaItem {
    resource_type: string;
    role_quota: number;
    tenant_quota: number;
    tenant_used: number;
    user_used: number;
    library_used?: number | null;
    /** -1 = unlimited */
    effective: number;
}

// Fetch the current user's effective quota (role + tenant) for all resource types.
export async function getEffectiveQuotaApi(): Promise<EffectiveQuotaItem[]> {
    const resp: any = await request.get("/api/v1/quota/effective");
    // request.get returns the unified envelope (response.data); items live under .data.
    // Guard against error envelopes (data null / an {exception} object): only an
    // array is usable — anything else would crash the caller's items.forEach.
    return Array.isArray(resp?.data) ? resp.data : [];
}
