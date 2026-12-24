import axios from "../request";

export interface AssistantItemDB {
    create_time: string;
    desc: string;
    id: string;
    logo?: string;
    name: string;
    update_time: string;
    user_id: number;
    user_name: string;
    status: number;
}

/**
 * 创建工具接口
 * POST请求
 * @returns Promise<any> 创建工具的结果
 */
export const createTool = async (data: any): Promise<any> => {
    return await axios.post(`/api/v1/tool`, data);
};

// Tools that exist only as capability switches for other clients (e.g. the
// desktop Work knowledge search). The platform UI never lists them.
const PLATFORM_HIDDEN_TOOL_KEYS = new Set(['bisheng_knowledge_search']);

type ToolGroupLike = { children?: Array<{ tool_key?: string }> };

export const hidePlatformHiddenTools = <T>(groups: T): T => {
    if (!Array.isArray(groups)) return groups;
    const kept: ToolGroupLike[] = [];
    for (const group of groups as ToolGroupLike[]) {
        const children = group?.children;
        if (!Array.isArray(children)) {
            kept.push(group);
            continue;
        }
        const visible = children.filter((tool) => !PLATFORM_HIDDEN_TOOL_KEYS.has(tool?.tool_key ?? ''));
        if (visible.length === 0 && children.length > 0) continue;
        kept.push(visible.length === children.length ? group : { ...group, children: visible });
    }
    return kept as T;
};

export const getToolsApi = async (
    type: 'all' | 'default' | 'custom' | 'mcp',
    options: { action?: 'visible'; view?: 'summary' } = {}
): Promise<any> => {
    const params = new URLSearchParams({ view: 'summary' });
    const preset = {
        all: '',
        default: '1',
        custom: '0',
        mcp: '2'
    }[type];
    if (preset) params.set('is_preset', preset);
    if (options.action) params.set('action', options.action);
    if (options.view) params.set('view', options.view);
    const query = params.toString();
    return hidePlatformHiddenTools(await axios.get(`/api/v1/tool${query ? `?${query}` : ''}`));
};

interface ToolEditDetail {
    id: string | number;
    extra: string | null;
    openapi_schema: string | null;
    children?: { tool_key?: string }[];
}

export const getToolEditDetailApi = async (id: number | string): Promise<ToolEditDetail> =>
    await axios.get<ToolEditDetail, ToolEditDetail>(`/api/v1/tool/${encodeURIComponent(id)}/edit-detail`);
export type ToolUsageMode = 'optional' | 'default' | 'auto';

export interface ToolUsageModeResult {
    tool_type_id: number;
    usage_mode: ToolUsageMode;
    default_checked: number | boolean;
    auto_enabled: number | boolean;
}

// Saves how end users meet one tool group. Errors are shown by the caller (rollback first).
export const setToolUsageModeApi = async (toolTypeId: number | string, usageMode: ToolUsageMode): Promise<ToolUsageModeResult> => {
    return await axios.patch(`/api/v1/tool/${toolTypeId}/usage-mode`, { usage_mode: usageMode }, { silent: true });
};

// Only the top-level migration flag is read here (the end-user catalog endpoint carries it).
export const getUsageModesMigratingApi = async (): Promise<boolean> => {
    const res = await axios.get(`/api/v1/dsh/capabilities`, { silent: true });
    return Boolean((res as { usage_modes_migrating?: boolean } | null)?.usage_modes_migrating);
};

/**
 * 修改工具接口
 * PUT请求
 * @param toolId string 工具的ID
 * @returns Promise<any> 修改工具的结果
 */
export const updateTool = async (data: any): Promise<any> => {
    return await axios.put(`/api/v1/tool`, data);
};

/**
 * 删除工具接口
 * DELETE请求
 * @returns Promise<any> 删除工具的结果
 */
export const deleteTool = async (id: number): Promise<any> => {
    return await axios({
        method: 'delete',
        url: '/api/v1/tool',
        data: {
            tool_type_id: id
        }
    })
};

// 修改内置工具配置。返回后端实际存下的配置（已脱敏），供列表就近回填。
export const updateToolApi = async (tool_id, extra): Promise<{ extra: string }> => {
    return await axios.post(`/api/v1/tool/config`, { tool_id, extra })
}

/**
 * 下载或解析tool schema的内容接口
 * POST请求
 * download_url string
 * file_content string
 * @returns Promise<any> 下载或解析tool schema的结果
 */
export type OpenApiSchemaSource = { download_url: string } | { file_content: string };

export const downloadToolSchema = async (data: OpenApiSchemaSource): Promise<any> => {
    return await axios.post(`/api/v1/tool/schema`, data);
};

/**
 * 解析mcp服务器配置接口
 */
let getMcpServeByConfigController: AbortController | null = null;
export const getMcpServeByConfig = async (data: { file_content: string }): Promise<any> => {
    if (getMcpServeByConfigController) {
        getMcpServeByConfigController.abort();
    }
    getMcpServeByConfigController = new AbortController();
    const promise = await axios.post(`/api/v1/tool/mcp/schema`, data, {
        signal: getMcpServeByConfigController.signal, // cancel abort
    });
    getMcpServeByConfigController = null;
    return promise;
}

/**
 * mcp测试接口
 */
export const testMcpApi = async (data: { file_content: string }) => {
    return await axios({
        method: 'post',
        url: '/api/v1/tool/mcp/test',
        data
    })
}


/**
 * 工具测试接口
 * @returns
 */
export interface SandboxConfView {
    endpoints: string[]
    token: string
    address_source: 'page' | 'deployment' | 'default'
    token_source: 'page' | 'deployment' | 'default'
    deployment_address: string
}

export const getSandboxConfApi = async (): Promise<SandboxConfView> => {
    // Lightweight lookup for the code-executor dialog. A non-super-admin caller
    // gets 403 here; `silent` keeps the interceptor from replacing the page with
    // the global /403 overlay.
    return await axios.get(`/api/v1/tool/sandbox_conf`, { silent: true })
}

export const saveSandboxConfApi = async (data: { endpoints: string[]; token: string }) => {
    return await axios.post(`/api/v1/tool/sandbox_conf`, data)
}

export const testSandboxConfApi = async (data: { endpoints: string[]; token: string }): Promise<{ results: { url: string; status: string }[] }> => {
    return await axios.post(`/api/v1/tool/sandbox_conf/test`, data)
}

export const testToolApi = async (data: {
    server_host: string
    extra: string
    auth_method: number
    auth_type: string
    api_key: string
    request_params: object
    api_location: string
    parameter_name: string
}): Promise<any> => {
    return await axios({
        method: 'post',
        url: '/api/v1/tool/test',
        data
    })
};

export const testSavedToolApi = async (toolTypeId: number, operationId: number, requestParams: Record<string, string>) => {
    return await axios.post(`/api/v1/tool/${toolTypeId}/operations/${operationId}/test`, { request_params: requestParams });
};
