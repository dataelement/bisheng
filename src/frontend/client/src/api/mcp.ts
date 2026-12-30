import type { McpActions, McpRequest } from '@bisheng/chat/mcp';
import request from './request';

const pending = '/api/v1/tool/mcp/pending';
export const mcpActions: McpActions = {
  async list(chatId, signal) {
    const response = await request.get<{ data: McpRequest[] }>(pending, {
      params: { chat_id: chatId }, signal, showError: false,
    });
    return response.data;
  },
  async authorize(id) {
    return (await request.post(`${pending}/${encodeURIComponent(id)}/authorize`)).data;
  },
  async resume(id, confirmWrite) {
    return (await request.post(`${pending}/${encodeURIComponent(id)}/resume`, { confirm_write: confirmWrite })).data;
  },
  async cancel(id) {
    return (await request.post(`${pending}/${encodeURIComponent(id)}/cancel`)).data;
  },
};

export type McpConnection = {
  tool_type_id: number;
  name: string;
  enterprise: string;
  account: string;
  status: 'connected' | 'expired' | 'disconnected';
};

const connections = '/api/v1/tool/mcp/oauth/connections';
export async function listMcpConnections(signal?: AbortSignal) {
  return (await request.get<{ data: McpConnection[] }>(connections, { signal })).data;
}

export async function disconnectMcp(id: number): Promise<{ revoked: boolean }> {
  return (await request.post(`${connections}/${id}/disconnect`)).data;
}
