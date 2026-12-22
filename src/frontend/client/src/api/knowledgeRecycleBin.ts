import request from "./request";
import { createApiStatusError } from "~/utils/apiStatusError";

export const RECYCLE_BATCH_LIMIT = 50;

export type RecycleStatus =
    | "deleting"
    | "trashed"
    | "restore_pending"
    | "restoring"
    | "purging"
    | "purge_failed";

export interface RecycleItem {
    resource_id: number;
    file_type: number;
    file_name: string;
    parent_path?: string | null;
    delete_time?: string | null;
    expire_time?: string | null;
    file_size?: number | null;
    status: RecycleStatus;
    restore_approval_request_id?: number;
    can_restore: boolean;
    can_purge: boolean;
    restore_block_reason?: string | null;
    error_message?: string | null;
    deleter_id?: number | null;
    deleter_name?: string | null;
}

export interface RecyclePage {
    data: RecycleItem[];
    next_cursor?: string | null;
    has_more: boolean;
    page_size: number;
    server_time?: string;
}

export interface RecycleListFilters {
    keyword?: string;
    deleter_id?: number;
    file_type?: number;
    sort_by: "file_name" | "file_type" | "file_size" | "delete_time";
    sort_order: "asc" | "desc";
}

export type RecycleAction = "restore" | "purge" | "clear";

interface RecycleMutationResult {
    items: Array<{
        resource_id: number;
        decision: "direct" | "pending" | "queued" | "invalid";
        error_message?: string;
        approval_instance_id?: number;
    }>;
}

interface ApiEnvelope<T> {
    status_code: number;
    status_message: string;
    data: T;
}

function unwrap<T>(result: ApiEnvelope<T>): T {
    if (result.status_code !== 200) throw createApiStatusError(result);
    return result.data;
}

function recycleBinUrl(spaceId: string) {
    return `/api/v1/knowledge/space/${encodeURIComponent(spaceId)}/recycle_bin`;
}

export async function getRecycleBinAccess(spaceId: string, signal?: AbortSignal) {
    const response = await request.get<ApiEnvelope<{ allowed: boolean }>>(recycleBinUrl(spaceId), {
        params: { access_only: true },
        showError: false,
        skipServiceMaintenance: true,
        signal,
    });
    return unwrap(response).allowed;
}

export async function listRecycleBin(
    spaceId: string,
    filters: RecycleListFilters,
    cursor?: string,
    signal?: AbortSignal,
) {
    return unwrap(await request.get<ApiEnvelope<RecyclePage>>(recycleBinUrl(spaceId), {
        params: { ...filters, cursor, page_size: 30 },
        signal,
    }));
}

export async function mutateRecycleBin(
    spaceId: string,
    action: RecycleAction,
    ids: number[],
): Promise<RecycleMutationResult> {
    const response: ApiEnvelope<RecycleMutationResult> = await request.post(
        `${recycleBinUrl(spaceId)}/${action}`,
        action === "clear" ? undefined : { ids },
    );
    return unwrap(response);
}
