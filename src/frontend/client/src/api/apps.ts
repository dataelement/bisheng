// @ts-strict-ignore
import { historyForHost } from "@bisheng/chat/core";
import { generateUUID } from "~/utils";
import request from "./request";

// 毕昇config
export async function getBysConfigApi() {
    return await request.get('/api/v1/env')
}

// 所有标签
export async function getAllLabelsApi() {
    return await request.get('/api/v1/tag')
}

// 获取首页展示的标签列表
export async function getHomeLabelApi() {
    return await request.get('/api/v1/tag/home')
}

// 更新首页展示的标签列表
export async function updateHomeLabelApi(tag_ids) {
    return await request.post('/api/v1/tag/home', {
        tag_ids
    })
}

/**
 * Fetch skill / workflow detail.
 * Set skip403Redirect to let the caller handle 403 instead of the global interceptor.
 */
export async function getFlowApi(
    flowId: string,
    version: string = 'v1',
    shareToken?: string,
    skip403Redirect?: boolean,
): Promise<any> {
    const headers = shareToken ? { 'share-token': shareToken } : {}

    return await request.get(`/api/${version}/flows/${flowId}`, { headers, skip403Redirect } as any)
}

/**
 * Fetch assistant detail.
 * Set skip403Redirect to let the caller handle 403 instead of the global interceptor.
 */
export const getAssistantDetailApi = async (
    id: string,
    shareToken?: string,
    skip403Redirect?: boolean,
    apiVersion: string = 'v1',
): Promise<any> => {
    const headers = shareToken ? { 'share-token': shareToken } : {}

    const response = await request.get<{
        status_code: number;
        data?: { desc?: string | null; description?: string | null };
    }>(`/api/${apiVersion}/assistant/info/${id}`, {
        headers,
        skip403Redirect,
    })

    if (response.status_code === 200 && response.data) {
        return {
            ...response,
            data: {
                ...response.data,
                description: response.data.desc ?? response.data.description ?? '',
            },
        }
    }
    return response
};

export const baseMsgItem = {
    id: Math.random() * 1000000,
    isSend: false,
    message: '',
    chatKey: '',
    thought: '',
    category: '',
    files: [],
    end: true,
    user_name: '',
    create_time: "",
    update_time: ""
}

/**
 * 赞 踩消息
 */
export const likeChatApi = (msgId, liked) => {
    liked && trackingApi({ message_id: msgId, operation_type: liked === 1 ? 'like' : 'dislike' });
    return request.post(`/api/v1/liked`, { message_id: msgId, liked });
};

/**
 * 点击复制上报
 * */
export const copyTrackingApi = (msgId) => {
    trackingApi({ message_id: msgId, operation_type: 'copy' });
    return request.post(`/api/v1/chat/copied`, { message_id: msgId });
}

/**
 * 踩消息反馈
 */
export const disLikeCommentApi = (message_id, comment) => {
    return request.post(`/api/v1/chat/comment`, { message_id, comment });
};

/**
 * Tracking
 */
export const trackingApi = (data: { message_id: string, operation_type: 'dislike' | 'like' | 'copy' }) => {
    return request.post(`/api/v1/session/chat/message/telemetry`, data);
}

/**
 * 技能 工作流详情
 */
export interface AppChatHistoryRequest { flowId: string; chatId: string; flowType: string; id?: number; shareToken?: string; apiVersion?: string }

export async function getRawAppChatHistoryApi({ flowId, chatId, id, shareToken, apiVersion = 'v1' }: AppChatHistoryRequest): Promise<unknown[]> {
    const headers = shareToken ? { 'share-token': shareToken } : {};
    const res = await request.get(`/api/${apiVersion}/chat/history?flow_id=${flowId}&chat_id=${chatId}&page_size=40&id=${id || ''}`, { headers });
    return res.status_code === 200 && Array.isArray(res.data) ? res.data : [];
}

export async function getChatHistoryApi({ flowId, chatId, flowType, id, shareToken, apiVersion = 'v1' }
    : { flowId: string, chatId: string, flowType: string, id?: number, shareToken?: string, apiVersion?: string }): Promise<any> {
    const rows = await getRawAppChatHistoryApi({ flowId, chatId, flowType, id, shareToken, apiVersion });
    return historyForHost(rows, { mode: Number(flowType) === 10 ? 'workflow' : 'assistant', sessionKey: chatId, pageKey: String(id ?? 'first') });
}


import { normalizeMinioObjectPath } from '~/utils/mediaAttachmentUtils';

/**
 * Refresh a MinIO presigned URL for a workstation chat attachment.
 */
export async function getWorkstationFileShareUrlApi(filepath: string): Promise<string> {
    const res: { data?: { url?: string } } = await request.get('/api/v1/workstation/files/share-url', {
        params: { filepath: normalizeMinioObjectPath(filepath) },
    });
    return res?.data?.url ?? '';
}

/**
 * 聊天窗上传文件
 */
export async function uploadChatFile(
    v,
    file: File | Blob,
    onProgress,
    uploadMode?: 'linsight' | 'workstation',
    fileName?: string,
    /** Aborts the request when the user removes the attachment mid-upload. */
    signal?: AbortSignal,
): Promise<any> {
    const resolvedName = fileName ?? (file instanceof File ? file.name : 'upload');
    const formData = new FormData();
    formData.append("file", file, resolvedName);
    if (uploadMode) {
        formData.append("endpoint", "custom");
        formData.append("file_id", generateUUID(32));
        formData.append("file_name", resolvedName);
    }
    const urlMap = {
        linsight: '/api/v1/linsight/workbench/upload-file',
        // Daily chat used to have its own endpoint, which stored files under
        // their raw filename — two users uploading "1.png" overwrote each other.
        // The shared endpoint already names objects by uuid.
        workstation: '/api/v1/knowledge/upload',
    };
    const url = uploadMode ? urlMap[uploadMode] : '/api/v1/knowledge/upload';
    return await request.post(url, formData, {
        headers: {
            "Content-Type": "multipart/form-data"
        },
        signal,
        onUploadProgress: (progressEvent) => {
            // Calculate progress percentage
            if (progressEvent.total) {
                const progress = Math.round((progressEvent.loaded * 100) / progressEvent.total);
                onProgress(progress);
            }
        }
    });
}

/**
 * 上传文件
 */
export async function uploadLibFile(data, config, type: 'knowledge' | 'icon', url) {
    const urls = {
        knowledge: '/api/v1/knowledge/upload',
        icon: '/api/v1/upload/icon',
    }
    return await request.post(url || urls[type], data, config);
}

// Function to upload the file with progress tracking
export const uploadFileWithProgress = async (file, callback, type: 'knowledge' | 'icon' = 'knowledge', url): Promise<any> => {
    try {
        const formData = new FormData();
        formData.append('file', file);

        const config = {
            headers: { 'Content-Type': 'multipart/form-data;charset=utf-8' },
            onUploadProgress: (progressEvent) => {
                const { loaded, total } = progressEvent;
                const progress = Math.round((loaded * 100) / total);
                console.log(`Upload progress: ${file.name} ${progress}%`);
                callback(progress)
                // You can update your UI with the progress information here
            },
        };

        // Convert the FormData to binary using the FileReader API
        const data = await uploadLibFile(formData, config, type, url);

        data && callback(100);

        console.log('Upload complete:', data);
        return data.data
        // Handle the response data as needed
    } catch (error) {
        console.error('Error uploading file:', error);
        return ''
        // Handle errors
    }
};

export async function getFrequently(page, limit, flowType?: number, tagId?: number | "uncategorized") {
    return await request.get('/api/v1/workstation/app/used', {
        params: {
            page,
            limit,
            flow_type: flowType,
            tag_id: tagId
        }
    })
}

/** Pin an app to the top of the used apps list */
export async function pinUsedAppApi(flowId: string) {
    return await request.post('/api/v1/workstation/app/used/pin', { flow_id: flowId });
}

/** Unpin an app from the used apps list */
export async function unpinUsedAppApi(flowId: string) {
    return await request.delete('/api/v1/workstation/app/used/pin', {
        data: { flow_id: flowId }
    });
}
/** Record that the user opened a hosted app so it lands in the recently-used list */
export async function recordUsedAppApi(flowId: string) {
    return await request.post('/api/v1/workstation/app/used/record', { flow_id: flowId });
}

/** F027 cursor waterfall. Pass the previous response's `nextCursor` to load more;
 * omit for the first page. Returns { list, hasMore, nextCursor }. */
export async function getUncategorized(
    cursor: string | null = null,
    pageSize: number = 8,
    keyword?: string,
    flowType?: number,
    includeHostedCanShare = false,
) {
    const res = await request.get('/api/v1/workstation/app/uncategorized', {
        params: {
            cursor: cursor || undefined,
            limit: pageSize,
            keyword: keyword || undefined,
            flow_type: flowType,
            include_hosted_can_share: includeHostedCanShare || undefined,
        }
    }) as { data?: { data?: unknown[]; has_more?: boolean; next_cursor?: string | null } }
    const env = res?.data || {}
    return { list: env.data || [], hasMore: !!env.has_more, nextCursor: env.next_cursor || null }
}


/** F027 cursor waterfall. Pass the previous response's `nextCursor` to load more;
 * omit for the first page. Returns { list, hasMore, nextCursor }. */
export const getChatOnlineApi = async (
    cursor: string | null,
    keyword: string,
    tag_id: number,
    pageSize = 8,
    action: 'visible' = 'visible',
    flowType?: number,
    includeHostedCanShare = false,
) => {
    const params: Record<string, unknown> = {
        cursor: cursor || undefined,
        keyword: keyword || undefined,
        limit: pageSize,
        action,
        flow_type: flowType,
        include_hosted_can_share: includeHostedCanShare || undefined,
    }
    if (tag_id !== -1 && tag_id != null) {
        params.tag_id = tag_id
    }

    const res = await request.get(`/api/v1/chat/online`, { params }) as {
        data?: { data?: unknown[]; has_more?: boolean; next_cursor?: string | null }
    }
    const env = res?.data || {}
    return { list: env.data || [], hasMore: !!env.has_more, nextCursor: env.next_cursor || null }
}

// Get recommended apps configured by admin
export const getRecommendedAppsApi = async () => {
    return await request.get('/api/v1/workstation/app/recommended')
}
/**
 * Pin/unpin an app in the used apps list.
 */
export async function pinAppApi(appId: string, pinned: boolean) {
    if (pinned) {
        return await pinUsedAppApi(appId)
    } else {
        return await unpinUsedAppApi(appId)
    }
}

/**
 * Get conversations for a specific app.
 * Returns sessions sorted by update_time descending, with latest message preview.
 */
export async function getAppConversationsApi(flowId: string, page: number = 1, limit: number = 100) {
    return await request.get('/api/v1/workstation/app/conversations', {
        params: { flow_id: flowId, page, limit }
    })
}

/**
 * Get all accessible apps for the current user (app switcher).
 * Reuses chat/online — backend returns sorted by last_chat_time desc.
 */
export async function getAllAccessibleAppsApi(params: {
    keyword?: string;
    cursor?: string | null;
    limit?: number;
}) {
    const res = await request.get('/api/v1/chat/online', {
        params: {
            keyword: params.keyword || undefined,
            cursor: params.cursor || undefined,
            limit: params.limit
        }
    }) as { data?: { data?: unknown[]; has_more?: boolean; next_cursor?: string | null } }
    const env = res?.data || {}
    return { list: env.data || [], hasMore: !!env.has_more, nextCursor: env.next_cursor || null }
}

export async function resolveExternalApp(id: string): Promise<string> {
    const response = await request.post(`/api/v1/workstation/external-apps/${encodeURIComponent(id)}/open`, {}) as { data: { url: string } };
    return response.data.url;
}
