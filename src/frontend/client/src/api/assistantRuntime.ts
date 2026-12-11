import type { RuntimeContextReceipt } from '@bisheng/chat';
import request from './request';

export interface AssistantRuntimeFile {
    file_id: string;
    file_name: string;
    file_url: string;
    content_hash?: string;
    warning?: string | null;
    size?: number;
}

export const ASSISTANT_FILE_ACCEPT = '.pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.txt,.md,.html,.wps,.dps,.et,.png,.jpg,.jpeg,.webp,.gif,.bmp';

export async function createAssistantRuntimeContext(assistantId: string, version: string, chatId?: string): Promise<RuntimeContextReceipt> {
    const url = version === 'v3' ? `/api/v3/assistant/${encodeURIComponent(assistantId)}/contexts` : '/api/v1/assistant/runtime/contexts';
    return await request.post(url, { assistant_id: assistantId, chat_id: chatId });
}

export async function uploadAssistantRuntimeFile(assistantId: string, version: string, context: RuntimeContextReceipt, file: File, signal?: AbortSignal): Promise<AssistantRuntimeFile> {
    const suffix = `contexts/${encodeURIComponent(context.context_id)}/attachments`;
    const url = version === 'v3' ? `/api/v3/assistant/${encodeURIComponent(assistantId)}/${suffix}` : `/api/v1/assistant/runtime/${suffix}`;
    const form = new FormData();
    form.append('file', file);
    return await request.post(url, form, { signal, ...(version === 'v3' ? { headers: { 'X-Assistant-Upload-Receipt': context.upload_receipt } } : {}) });
}

export async function getAssistantRuntimeFile(id: string): Promise<AssistantRuntimeFile> {
    return await request.get(`/api/v1/assistant/runtime/files/${encodeURIComponent(id)}/metadata`);
}
