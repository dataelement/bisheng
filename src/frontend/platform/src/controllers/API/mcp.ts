import type { McpActions, McpRequest } from '@bisheng/chat/mcp';
import request from '../request';

const pending = '/api/v1/tool/mcp/pending';
export const mcpActions: McpActions = {
    list: (chatId, signal) => request.get<McpRequest[], McpRequest[]>(pending, {
        params: { chat_id: chatId }, signal, silent: true,
    }),
    authorize: id => request.post(`${pending}/${encodeURIComponent(id)}/authorize`),
    resume: (id, confirmWrite) => request.post(`${pending}/${encodeURIComponent(id)}/resume`, { confirm_write: confirmWrite }),
    cancel: id => request.post(`${pending}/${encodeURIComponent(id)}/cancel`),
};

export type McpDraftInput = {
    id?: string;
    tool_type_id?: number;
    name: string;
    url: string;
    client_id?: string;
    client_secret?: string;
    scopes: string[];
    purpose: string;
};

export type McpDraft = Omit<McpDraftInput, 'id' | 'client_secret' | 'tool_type_id'> & {
    id: string;
    revision: number;
    tool_type_id: number | null;
    redirect_uri: string;
    issuer: string;
    has_secret: boolean;
    supported_scopes: string[];
    status: 'draft' | 'discovered' | 'authorizing' | 'verified' | 'failed' | 'published';
    stage: 'draft' | 'discover' | 'authorize' | 'identity' | 'catalog' | 'publish';
    enterprise: string;
    account: string;
    tools: { name: string; description?: string; inputSchema: object }[];
    affected_apps: string[];
};

const drafts = '/api/v1/tool/mcp/oauth/drafts';
const detail = (id: string) => `${drafts}/${encodeURIComponent(id)}`;
export const listMcpDrafts = () => request.get<McpDraft[], McpDraft[]>(drafts);
export const getMcpDraft = (id: string) => request.get<McpDraft, McpDraft>(detail(id));
export const saveMcpDraft = (input: McpDraftInput) => request.post<McpDraft, McpDraft>(drafts, input);
export const discoverMcp = (id: string) => request.post<McpDraft, McpDraft>(`${detail(id)}/discover`);
export const previewMcp = (id: string) => request.post<unknown, { authorization_url: string }>(`${detail(id)}/preview`);
export const publishMcp = (id: string, tools: string[], revision: number) =>
    request.post(`${detail(id)}/publish`, { tools, revision, confirmed: true });
