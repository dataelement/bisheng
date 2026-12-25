// @ts-strict-ignore
import { FlowType } from "../../types/flow";
import axios from "../request";

export const enum VariableType {
    /** 文本 */
    Text = "text",
    /** 下拉框 */
    Select = "select",
    /** 文件 */
    File = "file"
}
export interface Variable {
    id: string | number;
    update: boolean;
    name: string;
    maxLength: number;
    type: VariableType;
    nodeId: string;
    required: boolean;
    options: {
        key: string;
        value: string;
    }[];
    value?: string;
}
/**
 * get组件 variables 变量
 * params flow_id, node_id
 */
export function getVariablesApi(params) {
    return (axios.get(`/api/v1/variable/list`, { params }) as Promise<any[]>).then(res => {
        return res.map((item) => {
            const types = ['', VariableType.Text, VariableType.Select, VariableType.File]
            return {
                id: item.id,
                update: true,
                name: item.variable_name,
                type: types[item.value_type],
                nodeId: item.node_id,
                required: item.is_option === 1,
                maxLength: item.value_type === 1 ? item.value : '',
                options: item.value_type === 2 ? item.value
                    .split(',')
                    .map((op, i) => ({ key: i, value: op })) : [],
                value: ''
            }
        }) as Variable[]
    });
}

/**
 * 初始化 file key 与 flowId的关系
 */
// export function initFileKeyApi(flow_id, key) {
//     return axios.post(`/api/v1/report/save_template`, { key, flow_id });
// }

/**
 * 获取 report表单信息
 */
export function getReportFormApi(flow_id): Promise<any> {
    return axios.get(`/api/v1/report/report_temp`, {
        params: { flow_id }
    })
}

/**
 * Get JWT token for OnlyOffice editorConfig
 */
export function getOfficeTokenApi(editorConfig: unknown): Promise<{ token: string; config: { documentType: string; document: Record<string, unknown>; editorConfig: Record<string, unknown> } }> {
    return axios.post(`/api/v1/report/office_token`, editorConfig)
}

/**
 * Fetches a flow from the database by ID.
 *
 * @param {number} flowId - The ID of the flow to fetch.
 * @returns {Promise<any>} The flow data.
 * @throws Will throw an error if fetching fails.
 */
export async function getFlowApi(flowId: string, version: string = 'v1'): Promise<FlowType> {
    return await axios.get(`/api/${version}/flows/${flowId}`)
}

/**
 * 删除的技能 工作流详情
 */
export async function getDeleteFlowApi(chatId: string): Promise<FlowType> {
    return await axios.get(`/api/v1/chat/info?chat_id=${chatId}`)
}

/* app list — F027 cursor-based pagination.
 *   request:  { cursor?, pageSize, keyword, tag_id, type, managed, status, app_state, action }
 *   response: { data, page_size, has_more, next_cursor }
 *   The legacy `page_num` / `total` fields are gone (spec AC-02).
 *
 * F054: `type: 'app'` selects hosted applications (flow_type 35, the UNION's
 * third branch). Their five application states do NOT ride on `status` — that
 * column is projected to 2 (online) / 1 (everything else) so the existing
 * on/off switch keeps working, and the backend only honours `status ∈ {1,2}`.
 * The state filter is the separate `app_state` parameter.
 */
export async function getAppsApi(
    {
        cursor,
        pageSize = 20,
        keyword,
        tag_id = -1,
        type,
        managed,
        status,
        app_state,
        action = 'visible',
    }: {
        cursor?: string | null;
        pageSize?: number;
        keyword?: string;
        tag_id?: number;
        type?: 'assistant' | 'skill' | 'flow' | 'app' | 'external';
        managed?: any;
        status?: number;
        /** F054 hosted-application state; ignored by the other two types. */
        app_state?: string;
        action?: 'visible';
    },
): Promise<{ data: any[]; page_size: number; has_more: boolean; next_cursor: string | null }> {
    const tagIdStr = tag_id === -1 ? '' : `&tag_id=${tag_id}`
    const map = { assistant: 5, skill: 1, flow: 10, app: 35, external: 40 }
    const flowType = map[type] ? `&flow_type=${map[type]}` : ''
    const managedStr = (managed !== undefined && managed !== null && managed !== '')
        ? `&managed=${managed}`
        : '';
    const statusStr = (status === 1 || status === 2) ? `&status=${status}` : ''
    const appStateStr = app_state ? `&app_state=${encodeURIComponent(app_state)}` : ''
    const cursorStr = cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
    const res = await axios.get(
        `/api/v1/workflow/list?page_size=${pageSize}&name=${keyword ?? ''}${tagIdStr}${flowType}${managedStr}${statusStr}${appStateStr}&action=${action}${cursorStr}`,
    )
    const envelope = res as any as { data: any[]; page_size: number; has_more: boolean; next_cursor: string | null }
    const newData = envelope.data.map((item: any) => {
        if (item.flow_type !== 5) return item
        return {
            ...item,
            version_list: item.version_list || [],
        }
    })
    return { ...envelope, data: newData }
}

/**
 * Deletes a flow from the database.
 *
 * @param {string} flowId - The ID of the flow to delete.
 * @returns {Promise<any>} The deleted flow data.
 * @throws Will throw an error if deletion fails.
 */
export async function deleteFlowFromDatabase(flowId: string) {
    return await axios.delete(`/api/v1/flows/${flowId}`);
}

/**
 * 修改技能数据.
 *
 * @param {FlowType} updatedFlow - The updated flow data.
 * @returns {Promise<any>} The updated flow data.
 * @throws Will throw an error if the update fails.
 */
export async function updateFlowApi(
    updatedFlow: FlowType
): Promise<FlowType> {
    if (updatedFlow.logo) {
        // logo保存相对路径
        updatedFlow.logo = updatedFlow.logo.replace(/^\/\w+/, '')
    }
    return await axios.patch(`/api/v1/flows/${updatedFlow.id}`, {
        logo: updatedFlow.logo || '',
        name: updatedFlow.name,
        data: updatedFlow.data,
        description: updatedFlow.description,
        guide_word: updatedFlow.guide_word
    });
}

/**
 * 聊天窗上传文件
 */
export async function uploadChatFile(v, file: File, onProgress): Promise<any> {
    const formData = new FormData();
    formData.append("file", file);
    return await axios.post(`/api/v1/knowledge/upload`, formData, {
        headers: {
            "Content-Type": "multipart/form-data"
        },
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
 * 检查是否有编辑app权限
 */
export async function checkAppEditPermission(flowId, flowType) {
    return await axios.get(`/api/v1/workflow/write/auth`, {
        params: { flow_id: flowId, flow_type: flowType }
    });
}
