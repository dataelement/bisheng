// @ts-strict-ignore
import {LinsightInfo} from "~/store/linsight";
import request from "./request";
import { getShareTokenFromPath } from "~/utils/shareToken";

// 获取灵思会话信息
export function getLinsightSessionVersionList(ConversationId: string, shareToken: string): Promise<any> {
    const headers = shareToken ? {'share-token': shareToken} : {}
    return request.get('/api/v1/linsight/workbench/session-version-list', {
        params: {
            session_id: ConversationId
        },
        headers
    }).then(res => {
        return res.data.map(item => {
                return {
                    ...item,
                    sop: item.sop?.replace(/^---/, '')?.replace(/\`\`\`markdown/g, '```') ?? '' // strip markdown fences from legacy SOP text for plain rendering
                }
            }
        )
    });
}

// 获取灵思任务信息
export function getLinsightTaskList(versionId: string, linsight: LinsightInfo, shareToken: string): Promise<any> {
    const headers = shareToken ? {'share-token': shareToken} : {}
    return request.get('/api/v1/linsight/workbench/execute-task-detail', {
        params: {
            session_version_id: versionId
        },
        headers
    }).then(res => {
        if (linsight.status === 'terminated') {
            // 任务手动终止后，后端返回的数据status为in_progress的任务，需要修改为terminated
            return res.data.map(item => ({
                ...item,
                status: item.status === 'in_progress' ? 'terminated' : item.status
            }))
        }
        if (linsight.status === 'completed') {
            // Same leftover close as the backend completion sweep. A finished
            // run can still return in_progress / not_started rows; without this
            // the reloaded panel keeps spinning at "任务已完成 0/N".
            const keep = new Set(['success', 'failed', 'terminated']);
            return res.data.map(item => ({
                ...item,
                status: keep.has(item.status) ? item.status : 'terminated',
            }));
        }
        return res.data
    });
}


// F035 多轮对话：在已完成的同一会话里追加新一轮（复用同一 session_version + agent thread，保留上下文）
export function continueLinsight(session_version_id: string, question: string, model?: string): Promise<any> {
    return request.post('/api/v1/linsight/workbench/continue', {
        session_version_id,
        question,
        ...(model === undefined ? {} : { model }),
    });
}

// 用户任务中输入事件
export function userInputLinsightEvent(session_version_id: string, linsight_execute_task_id: string, input_content: string, files: any[]): Promise<any> {
    return request.post('/api/v1/linsight/workbench/user-input', {
        session_version_id,
        linsight_execute_task_id,
        input_content,
        files
    });
}

// 用户终止任务事件
export function userStopLinsightEvent(linsight_session_version_id: string): Promise<any> {
    return request.post('/api/v1/linsight/workbench/terminate-execute', {
        linsight_session_version_id
    });
}

// 获取灵思工具
export function getLinsightTools(): Promise<any> {
    return request.get('/api/v1/tool/linsight/preset');
}

/**
 * F035 Track H: skills for the end-user picker (plain login auth). The list
 * holds the turned-on skills plus recommended enterprise skills the user may
 * use but has not turned on (`enabled: false`, shown only as recommendations).
 */
export interface SelectableSkill {
    id?: number;
    name: string;
    display_name: string;
    description: string;
    /** Admin-preselected: selected once when the user first sees it (AC-29). */
    default_checked?: boolean;
    recommended?: boolean;
    /** False only for a recommended skill the user has not turned on. */
    enabled?: boolean;
}

/** Rows the skill picker, pruning and default preselection use (AC-28). */
export function pickerSkills(rows: SelectableSkill[]): SelectableSkill[] {
    return rows.filter((row) => row.enabled !== false);
}

export function getSelectableSkills(): Promise<SelectableSkill[]> {
    return request.get('/api/v1/linsight/skill/selectable', { showError: false, skipMaintenance: true, skip403Redirect: true }).then((res: any) => res?.data || []);
}


// 获取linsight剩余次数
export function inviteCode() {
    return request.get('/api/v1/invite/code');
};

// 绑定邀请码
export function bindInviteCode(code: string) {
    return request.post('/api/v1/invite/bind', {code});
}

// 检查文件解析状态
export function checkFileParseStatus(ids: string[]) {
    return request.post('/api/v1/linsight/workbench/file-parsing-status', {
        file_ids: ids
    })
}

// 检查sop排队状态
export function checkSopQueueStatus(id: string) {
    return request.get('/api/v1/linsight/workbench/queue-status', {
        params: {
            session_version_id: id
        }
    })
}

// Get case details based on SOP ID
// LEGACY (F035): kept only for the /linsight/case share page (read-only).
export function getCaseDetail(sop_id: string): Promise<any> {
    return request.get('/api/v1/linsight/sop/showcase/result', {
        params: {
            sop_id
        }
    })
}

export function getMdDownload(file_info: {
    file_url: string;
    file_name: string
}, to_type: 'pdf' | 'docx', sessionVersionId?: string): Promise<any> {
    const shareToken = getShareTokenFromPath();
    return request.post('/api/v1/linsight/workbench/download-md-to-pdf-or-docx', {
            file_info: file_info,
            to_type: to_type,
            // Lets the backend embed the md's workspace images into the document.
            session_version_id: sessionVersionId || null,
        }
        , {
            responseType: 'blob', // 确保这里设置了 responseType
            headers: shareToken ? { 'share-token': shareToken } : {},
        })
}

/**
 * Markdown deliverable with the workspace images it references: a zip
 * (`application/zip`) when at least one image resolves, else the md itself.
 */
export function getMdBundle(params: {
    session_version_id: string;
    file_url: string;
    file_name: string;
}): Promise<Blob> {
    const shareToken = getShareTokenFromPath();
    return request.post('/api/v1/linsight/workbench/download-md-bundle', params, {
        responseType: 'blob',
        headers: shareToken ? { 'share-token': shareToken } : {},
    });
}
