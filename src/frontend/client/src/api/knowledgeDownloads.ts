import request from "./request";

export interface DownloadSelection {
    file_ids?: number[];
    folder_ids?: number[];
}

export interface DownloadManifestEntry {
    path: string[];
    file_id: number | null;
    revision: string | null;
}

interface DownloadManifestPage {
    entries: DownloadManifestEntry[];
    next_cursor: string | null;
    skipped: number;
    failed: number;
}

interface DownloadArchiveResult {
    url: string;
    file_count?: number;
    folder_count?: number;
    skipped?: number;
    failed?: number;
}

interface DownloadResponse<T> {
    status_code: number;
    status_message?: string;
    data: T;
}

interface DownloadStreamResponse {
    data: ReadableStream<Uint8Array>;
    headers: Record<string, unknown>;
}

const endpoint = (spaceId: string) => `/api/v1/knowledge/space/${encodeURIComponent(spaceId)}/files`;
const permissionDeniedCodes = new Set([18040, 19000, 25001]);

function unwrapDownloadResponse<T>(result: DownloadResponse<T>): T {
    if (result.status_code !== 200) {
        throw Object.assign(new Error(result.status_message || "Download request failed"), result);
    }
    return result.data;
}

export class KnowledgeDownloadPermissionError extends Error {}

export async function getDownloadManifestPage(
    spaceId: string,
    selection: DownloadSelection,
    cursor: string | null,
    signal: AbortSignal,
): Promise<DownloadManifestPage> {
    const options = { signal, skipServiceMaintenance: true };
    const result: DownloadResponse<DownloadManifestPage> = await request.post(
        `${endpoint(spaceId)}/download-manifest`,
        { ...selection, cursor },
        options,
    );
    return unwrapDownloadResponse(result);
}

export async function getDownloadArchive(
    spaceId: string, selection: DownloadSelection, signal: AbortSignal,
): Promise<DownloadArchiveResult> {
    const options = { signal, skipServiceMaintenance: true };
    const result: DownloadResponse<DownloadArchiveResult> = await request.post(
        `${endpoint(spaceId)}/batch-download`, selection, options,
    );
    return unwrapDownloadResponse(result);
}

export async function openDownloadStream(
    spaceId: string, fileId: number, revision: string, signal: AbortSignal,
): Promise<ReadableStream<Uint8Array>> {
    const options = {
        params: { revision },
        signal,
        adapter: "fetch",
        responseType: "stream" as const,
        withCredentials: true,
        skipServiceMaintenance: true,
    };
    const response = await request.getResponse<DownloadStreamResponse>(
        `${endpoint(spaceId)}/${fileId}/download`, options,
    );
    const contentType = String(response.headers["content-type"] ?? "");
    if (contentType.startsWith("application/octet-stream")) {
        return response.data;
    }
    if (contentType.includes("json")) {
        const result: DownloadResponse<unknown> = await new Response(response.data).json();
        if (permissionDeniedCodes.has(result.status_code)) {
            throw new KnowledgeDownloadPermissionError();
        }
        unwrapDownloadResponse(result);
    } else {
        await response.data?.cancel().catch(() => undefined);
    }
    throw new Error("Invalid download stream");
}
