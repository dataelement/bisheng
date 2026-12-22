import request from '@/controllers/request';

export const assistantRuntimeSkillsQueryKey = ['assistant-runtime-skills'] as const;

export interface AssistantRuntimeScope {
    assistant_id?: string;
    workflow_id?: string;
    node_id?: string;
    version_id?: number;
}

export interface SkillBinding {
    skill_id: number;
    name: string;
    kind: 'tenant' | 'personal';
    owner_user_id?: number | null;
    status: string;
}

export interface AssistantModelChoices {
    candidates: { id: string; name: string; provider_id?: number | string; provider_name?: string; visual?: boolean }[];
    current: { id: string; name: string; visible: boolean; valid: boolean; online: boolean } | null;
}

export interface AssistantSkillChoices {
    candidates: SkillBinding[];
    selected: SkillBinding[];
}

export interface RuntimeFile {
    file_id: string;
    file_name: string;
    file_url: string;
    content_hash?: string;
    size?: number;
    warning?: string | null;
    attachment_id?: string;
}

export interface RuntimeContext {
    context_id: string;
    expires_at: string;
    upload_receipt?: string;
}

export async function getAssistantRuntimeModels(scope: AssistantRuntimeScope): Promise<AssistantModelChoices> {
    return await request.get('/api/v1/assistant/runtime/models', { params: scope });
}

export async function getAssistantRuntimeSkills(scope: AssistantRuntimeScope): Promise<AssistantSkillChoices> {
    return await request.get('/api/v1/assistant/runtime/skills', { params: scope });
}

export async function createAssistantRuntimeContext(scope: AssistantRuntimeScope & { debug?: boolean; chat_id?: string }): Promise<RuntimeContext> {
    return await request.post('/api/v1/assistant/runtime/contexts', scope);
}

export async function touchAssistantRuntimeContext(id: string): Promise<unknown> {
    return await request.post(`/api/v1/assistant/runtime/contexts/${encodeURIComponent(id)}/heartbeat`);
}

export async function closeAssistantRuntimeContext(id: string): Promise<unknown> {
    return await request.delete(`/api/v1/assistant/runtime/contexts/${encodeURIComponent(id)}`, { adapter: 'fetch', fetchOptions: { keepalive: true } });
}

export async function uploadAssistantRuntimeFile(id: string, file: File): Promise<RuntimeFile> {
    const form = new FormData();
    form.append('file', file);
    return await request.post(`/api/v1/assistant/runtime/contexts/${encodeURIComponent(id)}/attachments`, form, { showError: false });
}

export async function getAssistantRuntimeFile(id: string): Promise<RuntimeFile> {
    return await request.get(`/api/v1/assistant/runtime/files/${encodeURIComponent(id)}/metadata`);
}

export async function getAssistantRuntimeFileContent(id: string, signal?: AbortSignal): Promise<Blob> {
    return await request.get(`/api/v1/assistant/runtime/files/${encodeURIComponent(id)}`, { responseType: 'blob', signal });
}
