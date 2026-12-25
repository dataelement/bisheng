// @ts-strict-ignore
import { getCitationAccessScope } from "../citationScope";
import { AppType } from "@/types/app";
import originAxios, { type AxiosRequestConfig } from "axios";
import { AppConfig } from "../../types/api/app";
import { FlowType } from "../../types/flow";
import axios from "../request";

export const paramsSerializer = (params) => {
  return Object.keys(params)
    .map((key) => {
      const value = params[key];
      if (value === undefined) {
        return null; // 只返回非undefined的值
      }
      if (Array.isArray(value)) {
        return value.map((val) => `${key}=${val}`).join("&");
      }
      return `${key}=${value}`;
    })
    .filter((item) => item !== null) // 过滤掉值为null的项
    .join("&");
};

export type { ChatCitation, ChatCitationItem } from "@bisheng/chat/citations";
import type { ChatCitation } from "@bisheng/chat/citations";

function citationCacheKey(id: string, scope = getCitationAccessScope()) {
  return JSON.stringify([scope, id]);
}
const citationDetailMemoryCache: Record<string, ChatCitation> = {};
const citationFreshRequestCache = new Map<string, Promise<ChatCitation>>();
const citationResolveRequestCache: Record<string, Promise<ChatCitation[]>> = {};

export type CitationUnresolvedReason = "forbidden" | "expired";

const citationReasonCache: Record<string, CitationUnresolvedReason> = {};

export function getCitationUnresolvedReason(citationId: string): CitationUnresolvedReason | undefined {
  return citationReasonCache[citationCacheKey(citationId)];
}

function citationRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}
const citationRequestOptions: AxiosRequestConfig & { silent: boolean } = { silent: true };
function citationReasonFromPayload(payload: unknown): CitationUnresolvedReason {
  const record = citationRecord(payload);
  const reason = citationRecord(record.data).reason ?? record.reason;
  if (reason === "expired") {
    return "expired";
  }
  return "forbidden";
}

function throwCitationResolveError(
  citationId: string,
  payload: unknown,
  scope = getCitationAccessScope(),
): never {
  const reason = citationReasonFromPayload(payload);
  citationReasonCache[citationCacheKey(citationId, scope)] = reason;
  throw Object.assign(new Error(reason === "expired" ? "citation expired" : "citation forbidden"), {
    citationForbidden: reason !== "expired",
    citationExpired: reason === "expired",
  });
}

export async function getCitationDetail(
  citationId: string,
  options?: { fresh?: boolean },
): Promise<ChatCitation> {
  const scope = getCitationAccessScope();
  if (!options?.fresh && citationDetailMemoryCache[citationCacheKey(citationId, scope)]) {
    return citationDetailMemoryCache[citationCacheKey(citationId, scope)];
  }

  if (options?.fresh) {
    const key = citationCacheKey(citationId, scope);
    const pending = citationFreshRequestCache.get(key);
    if (pending) return pending;
    const request = readCitationDetail(citationId, scope).finally(() => {
      if (citationFreshRequestCache.get(key) === request) citationFreshRequestCache.delete(key);
    });
    citationFreshRequestCache.set(key, request);
    return request;
  }
  return readCitationDetail(citationId, scope);
}

async function readCitationDetail(citationId: string, scope: string): Promise<ChatCitation> {
  try {
    const detail = await axios.get<unknown, ChatCitation & { status_code?: number }>(
      `/api/v1/citations/${encodeURIComponent(citationId)}`,
      citationRequestOptions,
    );
    if (detail?.status_code === 404) {
      throwCitationResolveError(citationId, detail, scope);
    }
    if (detail?.citationId) {
      citationDetailMemoryCache[citationCacheKey(detail.citationId, scope)] = detail;
      delete citationReasonCache[citationCacheKey(detail.citationId, scope)];
    }
    citationDetailMemoryCache[citationCacheKey(citationId, scope)] = detail;
    return detail;
  } catch (error: unknown) {
    const failure = citationRecord(error);
    if (failure.citationForbidden || failure.citationExpired) throw error;
    const envelope = citationRecord(citationRecord(failure.response).data);
    const status = failure.status_code || envelope.status_code;
    if (status === 404) throwCitationResolveError(citationId, envelope, scope);
    throw error;
  }
}

export async function resolveCitationDetails(citationIds: string[]): Promise<ChatCitation[]> {
  const scope = getCitationAccessScope();
  const uniqueCitationIds = Array.from(
    new Set(citationIds.filter((citationId) => citationId && !citationId.startsWith("citation:"))),
  ).filter((citationId) => !citationDetailMemoryCache[citationCacheKey(citationId, scope)]);

  if (!uniqueCitationIds.length) {
    return citationIds
      .map((citationId) => citationDetailMemoryCache[citationCacheKey(citationId, scope)])
      .filter(Boolean);
  }

  const requestKey = citationCacheKey(uniqueCitationIds.sort().join("|"), scope);
  const pendingRequest = citationResolveRequestCache[requestKey];
  const resolvedItems = pendingRequest
    ? await pendingRequest
    : await (citationResolveRequestCache[requestKey] = axios
        .post<unknown, { items?: ChatCitation[]; unresolved?: { citationId?: string; reason?: string }[] }>(
          `/api/v1/citations/resolve`,
          {
            citationIds: uniqueCitationIds,
          },
          citationRequestOptions,
        )
        .then((response) => {
          const items = Array.isArray(response?.items) ? response.items : [];
          items.forEach((detail) => {
            if (detail?.citationId) {
              citationDetailMemoryCache[citationCacheKey(detail.citationId, scope)] = detail;
              delete citationReasonCache[citationCacheKey(detail.citationId, scope)];
            }
          });
          const unresolved = Array.isArray(response?.unresolved) ? response.unresolved : [];
          unresolved.forEach((entry) => {
            if (entry?.citationId && (entry.reason === "expired" || entry.reason === "forbidden")) {
              citationReasonCache[citationCacheKey(entry.citationId, scope)] = entry.reason;
            }
          });
          return items;
        })
        .finally(() => {
          delete citationResolveRequestCache[requestKey];
        }));

  return citationIds
    .map((citationId) => citationDetailMemoryCache[citationCacheKey(citationId, scope)])
    .filter(Boolean)
    .concat(resolvedItems.filter((detail) => detail?.citationId && !citationIds.includes(detail.citationId)));
}

/**
 * Fetches all objects from the API endpoint.
 *
 * @returns  A promise that resolves to an AxiosResponse containing all the objects.
 */
export async function getAll() {
  return await axios.get(`/api/v1/all`);
}

/**
 * 读取 saved 组件s
 */
export async function getComponents(): Promise<any[]> {
  return await axios.get(`/api/v1/component`);
}
/**
 * save 组件
 */
export async function saveComponent(data): Promise<any[]> {
  return await axios.post(`/api/v1/component`, data);
}

/**
 * 覆盖 组件
 */
export async function overridComponent(data): Promise<any[]> {
  return await axios.patch(`/api/v1/component`, data);
}
/**
 * 删除 组件
 */
export async function delComponentApi(name): Promise<any> {
  return await axios.delete(`/api/v1/component`, { data: { name } });
}
/**
 * 获取平台配置
 */
export async function getAppConfig(): Promise<AppConfig> {
  return await axios.get(`/api/v1/env`);
}
/**
 * 获取平台配置
 */
export async function saveThemeApi(data: string): Promise<any> {
  return await axios.post(`/api/v1/web/config`, { value: data });
}

export interface BrandText {
  zh: string;
  en: string;
}

export interface BrandAsset {
  url: string;
  relative_path?: string;
  file_name?: string;
}

export interface BrandAssetOption extends BrandAsset {
  is_default?: boolean;
}

export interface BrandAssets {
  favicon: BrandAsset;
  loginHeroLight: BrandAsset;
  loginHeroDark: BrandAsset;
  headerLogoLight: BrandAsset;
  headerLogoDark: BrandAsset;
}

export interface BrandLoading {
  icon?: BrandAsset | null;
  iconOptions?: BrandAsset[];
  animation: "" | "animate-spin" | "animate-pulse" | "animate-bounce";
}

export type WorkbenchTheme = "blue" | "green";

export interface BrandConfig {
  brandName: BrandText;
  linsightAgentName: BrandText;
  assets: BrandAssets;
  loading: BrandLoading;
  URLLoadingIcon?: string;
  /** Workbench (end-user app) accent theme preset. */
  workbenchTheme?: WorkbenchTheme;
}

export type BrandConfigUpdate = Omit<BrandConfig, "linsightAgentName">;

export type BrandAssetCategory = keyof BrandAssets | "loadingIcon";

export async function getBrandConfigApi(): Promise<BrandConfig> {
  return await axios.get(`/api/v1/brand/config`);
}

export async function saveBrandConfigApi(data: BrandConfigUpdate): Promise<BrandConfig> {
  return await axios.put(`/api/v1/brand/config`, data);
}

export async function getBrandAssetOptionsApi(category: BrandAssetCategory): Promise<BrandAssetOption[]> {
  return await axios.get(`/api/v1/brand/assets/options`, { params: { category } });
}

export async function uploadBrandAssetApi(data: FormData): Promise<BrandAsset> {
  return await axios.post(`/api/v1/brand/assets`, data, {
    headers: { "Content-Type": "multipart/form-data" },
  });
}

export async function deleteBrandAssetApi(
  category: BrandAssetCategory,
  relativePath: string,
): Promise<BrandAsset> {
  return await axios.delete(`/api/v1/brand/assets`, {
    params: { category, relative_path: relativePath },
  });
}
/**
 * Reads all templates from the database.
 *
 * @returns The flows data.
 * @throws Will throw an error if reading fails.
 */
export async function readTempsDatabase(type, id?: number): Promise<FlowType[]> {
  const typeMap = {
    [AppType.FLOW]: 10,
    [AppType.ASSISTANT]: 5,
  };
  return await axios.get(`/api/v1/skill/template?flow_type=${typeMap[type]}${id ? "&id=" + id : ""}`);
}

/**
 * 创建模板.(工作流\助手\技能)
 *
 * @param data {flow_id name description}
 * @returns  null.
 */
export function createTempApi(params, type) {
  const map = { assistant: 5, skill: 1, flow: 10 };
  return axios.post(`/api/v1/skill/template/create`, { ...params, flow_type: map[type] });
}

/**
 * 删除模板.
 *
 * @param data {flow_id name description}
 * @returns  null.
 */
export function deleteTempApi(temp_id) {
  return axios.delete(`/api/v1/skill/template/${temp_id}`);
}

/**
 * 修改模板.
 *
 * @param data {flow_id name description}
 * @returns  null.
 */
export function updateTempApi(temp_id, data) {
  return axios.post(`/api/v1/skill/template/${temp_id}`, data);
}

/**
 * 获取知识库列表
 * type 0文件库 1qa库
 */
// F027: cursor-based pagination.
//   request:  { cursor?, pageSize, name, type, action }
//   response: { data: any[], page_size, has_more, next_cursor }
//   The legacy `total` / `page_num` fields are gone (spec AC-01).
export async function readFileLibDatabase({
  cursor,
  pageSize = 20,
  name = "",
  type = 0,
  action = "visible",
  has_abnormal,
}: {
  cursor?: string | null;
  pageSize?: number;
  name?: string;
  type?: number;
  action?: "visible";
  has_abnormal?: boolean;
}): Promise<{ data: any[]; page_size: number; has_more: boolean; next_cursor: string | null }> {
  const response = await axios.get("/api/v1/knowledge", {
    params: {
      action,
      page_size: pageSize,
      name,
      type,
      ...(cursor ? { cursor } : {}),
      ...(has_abnormal ? { has_abnormal: true } : {}),
    },
  });
  return response as any;
}

/**
 * 复制qa知识库
 */
export async function copyQaDatabase(knowledge_id, knowledge_name) {
  await axios.post(`/api/v1/knowledge/qa/copy`, { knowledge_id, knowledge_name });
}
/**
 * 获取知识库下文件列表
 */
export async function readFileByLibDatabase({ id, page, pageSize = 20, name = "", status, file_ids }) {
  if (Array.isArray(status)) {
    if (status?.includes(1)) {
      // 4合并到解析中
      status.push(4);
    } else {
      status = status?.filter((item) => item !== 4);
    }
  }

  const params = {
    page_num: page,
    page_size: pageSize,
    file_name: name,
    status: status === 999 ? undefined : status,
    file_ids,
  };
  const response: { data: any[]; total: number; writeable: any } = await axios.get(
    `/api/v1/knowledge/file_list/${id}`,
    {
      params,
      paramsSerializer,
    },
  );

  return response;
  // return { data, writeable, pages: Math.ceil(total / pageSize) }
}
/**
 * 添加元数据
 */
export async function addMetadata(knowledge_id, metadata_fields) {
  await axios.post(`/api/v1/knowledge/add_metadata_fields`, {
    knowledge_id: knowledge_id,
    metadata_fields: metadata_fields,
  });
}
/**
 * 修改元数据名称
 */
export async function updateMetadataFields(
  knowledge_id: string | number,
  updates: Array<{ old_field_name: string; new_field_name: string }>,
) {
  await axios.put(`/api/v1/knowledge/update_metadata_fields`, {
    knowledge_id: knowledge_id,
    metadata_fields: updates,
  });
}
/**
 * 删除元数据
 */
export async function deleteMetadataFields(knowledge_id: string | number, fieldNames: string[]) {
  await axios.delete(`/api/v1/knowledge/delete_metadata_fields`, {
    data: {
      knowledge_id: knowledge_id,
      field_names: fieldNames,
    },
  });
}

/**
 * 重试解析文件
 */
export async function retryKnowledgeFileApi(data) {
  await axios.post(`/api/v1/knowledge/retry`, data);
}

/**
 * 上传文件
 */
export async function uploadLibFile(data, config, type: "knowledge" | "icon", url) {
  const urls = {
    knowledge: "/api/v1/knowledge/upload",
    icon: "/api/v1/upload/icon",
  };
  return await axios.post(url || urls[type], data, config);
}

export async function importKnowledgeWebLinkApi(
  knowledgeId: string | number,
  data: { url: string; title?: string; overwrite?: boolean; parent_id?: number | null },
  signal?: AbortSignal,
) {
  return await axios.post(`/api/v1/knowledge/space/${knowledgeId}/web-links`, data, { silent: true, ...(signal ? { signal } : {}) });
}

//调整分段策略
export async function rebUploadFile(data) {
  return await axios.post(`/api/v1/knowledge/process/rebuild`, data);
}

// 用 fetch 实现 POST 方式的 SSE
/**
 * 预览文档分片（轮询模式）。
 * 首次请求创建任务，返回任务标识；随后访问 `/api/v1/knowledge/preview/Polling` 轮询状态。
 * @param {Record<string, any>} data 请求体
 * @param {(eventType: string, payload: any) => void} onEvent 事件回调
 * @param {{ pollInterval?: number }} [options] 轮询配置
 * @returns {() => void} 取消函数
 */
export function previewFileSplitApi(
  data: Record<string, any>,
  onEvent: (eventType: string, payload: any) => void,
  options: { pollInterval?: number } = {},
) {
  const createController = new AbortController();
  const pollingController = new AbortController();
  const createSignal = createController.signal;
  const pollingSignal = pollingController.signal;
  const pollInterval = Math.max(1000, options.pollInterval || 2000);
  let pollTimer = null;
  let isFinished = false;

  const clear = () => {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    createController.abort();
    pollingController.abort();
  };

  const emitError = (payload) => {
    onEvent("error", {
      code: payload?.code || 10952,
      message: payload?.message || "文档解析失败",
      data: payload?.data,
      ...payload,
    });
  };

  /**
   * 轮询状态请求。
   * @param {string} taskId 任务标识
   */
  /**
   * 轮询状态请求。
   * @param {string} previewFileId 预览任务标识
   */
  const pollStatus = (previewFileId) => {
    if (isFinished) return;
    console.log("开始轮询状态, preview_file_id:", previewFileId);
    axios
      .get(`/api/v1/knowledge/preview/status`, {
        params: { preview_file_id: previewFileId },
        signal: pollingSignal,
      })
      .then((result: any) => {
        // axios 拦截器已经返回了 response.data.data，所以这里直接使用 result
        // 后端返回格式: resp_200(data=file_status)，其中 file_status 是 {"status":"processing"} 或 {"status":"completed","data":{...}}
        // 经过拦截器后，result 应该是: {"status":"processing"} 或 {"status":"completed","data":{...}}
        console.log("轮询状态响应:", result);
        const status: string = result?.status;
        const payload = result?.data;
        const code = result?.code;
        const message = result?.message;

        if (!status || typeof status !== "string") {
          console.error("轮询响应缺少 status 字段或格式异常:", result);
          isFinished = true;
          emitError({ message: "轮询响应格式异常" });
          return;
        }

        switch (status) {
          case "processing":
            onEvent("processing", payload || {});
            if (!isFinished) {
              pollTimer = setTimeout(() => pollStatus(previewFileId), pollInterval);
            }
            break;
          case "completed":
            isFinished = true;
            onEvent("completed", payload || {});
            onEvent("closed", { message: "轮询完成" });
            break;
          case "error":
            isFinished = true;
            emitError({ code, message, ...(payload || {}) });
            break;
          case "canceled":
            isFinished = true;
            onEvent("canceled", payload || {});
            break;
          default:
            // 未知状态视为错误
            console.warn("未知的轮询状态:", status);
            isFinished = true;
            emitError({ code, message: message || `未知状态: ${status}` });
        }
      })
      .catch((err) => {
        console.error("preview 轮询请求失败", err);

        if (
          err?.kind === "canceled" ||
          originAxios.isCancel?.(err) ||
          err?.code === "ERR_CANCELED" ||
          err?.name === "CanceledError"
        ) {
          return;
        }
        isFinished = true;
        onEvent("error", err);
      });
  };

  axios
    .post("/api/v1/knowledge/preview", data, {
      signal: createSignal,
    })
    .then((result: any) => {
      console.log("preview 创建任务响应:", result);

      if (!result || isFinished) {
        console.warn("预览任务创建响应为空或已结束");
        return;
      }
      const previewFileId = result?.preview_file_id || result?.previewFileId;

      if (previewFileId) {
        console.log("获取到 preview_file_id:", previewFileId, "开始轮询");
        // 立即开始第一次轮询
        pollStatus(previewFileId);
        return;
      }

      // 如果没有 preview_file_id，可能是响应格式异常
      console.error("任务创建失败：未找到 preview_file_id，响应数据:", JSON.stringify(result));
      isFinished = true;
      emitError({ message: "任务创建失败：响应中缺少任务ID，请检查后端接口返回格式" });
    })
    .catch((err) => {
      console.error("preview 请求失败", err);

      if (
        err?.kind === "canceled" ||
        originAxios.isCancel?.(err) ||
        err?.code === "ERR_CANCELED" ||
        err?.name === "CanceledError"
      ) {
        return;
      }
      isFinished = true;
      onEvent("error", err);
    });

  return () => {
    isFinished = true;
    clear();
  };
}

/**
 * 删除知识库分块内容(预览时)
 */
export async function delChunkInPreviewApi(data) {
  return await axios.delete(`/api/v1/knowledge/preview`, { data });
}

/**
 * 跟新知识库分块内容
 */
export async function updatePreviewChunkApi(data) {
  return await axios.put(`/api/v1/knowledge/preview`, data);
}

/**
 * 创建支持库
 */
export async function createFileLib(data) {
  return await axios.post(`/api/v1/knowledge/create`, data);
}

/**
 * 删除支持库
 */
export async function deleteFileLib(id) {
  return await axios.delete(`/api/v1/knowledge/`, { data: { knowledge_id: id } });
}

/**
 * 获取Qa问题列表
 */
export async function getQaList(id, data: { page; pageSize; keyword }) {
  return await axios.get(`/api/v1/knowledge/qa/list/${id}`, {
    params: {
      page_size: data.pageSize,
      page_num: data.page,
      keyword: data.keyword,
    },
  });
}

/**
 * 导出QA文件
 */
export async function getQaFile(id): Promise<{ file_list: string[] }> {
  return await axios.get(`/api/v1/knowledge/qa/export/${id}`);
}

/**
 * 导入QA文件
 */
export async function postImportQaFile(
  id,
  params: { url: string; preview_upload_ref: string },
): Promise<{
  result: {
    answers: string;
    questions: string[];
  }[];
}> {
  const { url, preview_upload_ref } = params;
  return await axios.post(`/api/v1/knowledge/qa/import/${id}`, {
    file_list: [url],
    preview_upload_refs: [preview_upload_ref],
  });
}

/**
 * 预览QA文件
 */
export async function getQaFilePreview(
  id,
  params: { url: string; preview_upload_ref: string; size?: number; offset?: number },
): Promise<{
  result: {
    answers: string;
    questions: string[];
  }[];
}> {
  const { url, size, offset, preview_upload_ref } = params;
  return await axios.post(`/api/v1/knowledge/qa/preview/${id}`, {
    file_url: url,
    preview_upload_ref,
    size,
    offset,
  });
}

/**
 * 修改qa状态
 */
export async function updateQaStatus(id, status) {
  return await axios.post(`/api/v1/knowledge/qa/status_switch`, {
    id,
    status,
  });
}

/**
 * Qa问题新增/修改
 */
export async function updateQa(id, data: { questions; answers; knowledge_id; source; id?: any }) {
  if (id) {
    data.id = id;
  }

  return await axios.post(`/api/v1/knowledge/qa/add`, data);
}

/**
 * 删除Qa问题
 */
export async function deleteQa(ids) {
  return await axios.delete(`/api/v1/knowledge/qa/delete`, {
    data: { ids },
  });
}

/**
 * 获取Qa问题详情
 */
export async function getQaDetail(id) {
  return await axios.get(`/api/v1/knowledge/qa/detail?id=${id}`);
}

/**
 * 添加相似问到问题
 */
export async function addSimilarQa(data: { ids: string[]; question: string }) {
  return await axios.post(`/api/v1/knowledge/qa/append`, data);
}

/**
 * 生成相似问
 */
export async function generateSimilarQa(question, anwser) {
  return await axios.post(`/api/v1/knowledge/qa/auto_question`, {
    ori_question: question,
    anwser: anwser,
    number: 3,
  });
}

/**
 * 获取知识库详情
 */
export async function getKnowledgeDetailApi(knowledge_id): Promise<any[]> {
  const queryStr = knowledge_id.map((id) => `knowledge_id=${id}`).join("&");
  return await axios.get(`/api/v1/knowledge/info?${queryStr}`);
}

/**
 * 获取RT服务列表（包含已删除data）
 */
export async function getAllServicesApi(): Promise<any[]> {
  return await axios.get(`/api/v1/finetune/server/filters`);
}

/**
 * 获取发布模型的状态信息
 */
export async function getModelInfoApi(id) {
  return await axios.get(`/api/v1/server/model/${id}`);
}

/**
 * 获取会话消息记录
 *
 * @param id flow_id chat_id - .
 * @returns {Promise<any>} his data.
 */
export interface MessageDB {
  /** 场景 */
  category: string;
  chat_id: string;
  create_time: string;
  extra: string;
  /** 文件列表 */
  files: string;
  flow_id: string;
  id: number;
  /** 日志 */
  intermediate_steps: string;
  /** 机器人回复 */
  is_bot: boolean;
  /** 已点赞 */
  liked: number;
  /** 消息内容 */
  message: string;
  receiver: null;
  remark: null;
  sender: string;
  solved: number;
  /** 有溯源 */
  source: number;
  type: string;
  update_time: string;
  user_id: number;
}

export async function getChatHistory(
  flowId: string,
  chatId: string,
  pageSize: number,
  id?: number,
): Promise<MessageDB[]> {
  // hack Switch API URL based on routing
  let url = "/api/v1/chat/history";
  if (location.pathname.indexOf("/log/chatlog") || location.pathname.indexOf("/label/chat")) {
    url = "/api/v1/session/chat/history";
  }
  return await axios.get(`${url}?flow_id=${flowId}&chat_id=${chatId}&page_size=${pageSize}&id=${id || ""}`);
}

// fetch(`/upload/${id}`, {
//   method: "POST",
//   body: formData,
// });
/**
 * Uploads a file to the server.
 * @param {File} file - The file to upload.
 * @param {string} id - The ID of the flow to upload the file to.
 */
export async function uploadFile(file: File, id: string): Promise<any> {
  const formData = new FormData();
  formData.append("file", file);
  return await axios.post(`/api/v1/upload/${id}`, formData);
}

/**
 * 获取gpu
 *
 */
export async function GPUlistApi(): Promise<any> {
  return await axios.get(`/api/v1/server/GPU`);
}
export async function GPUlistByFinetuneApi(): Promise<any> {
  return await axios.get(`/api/v1/finetune/gpu`);
}
export async function getWorkstationConfigApi(purpose?: "navigation"): Promise<any> {
  return await axios.get(`api/v1/workstation/config`, purpose ? { params: { purpose } } : undefined);
}
// 工作台日常配置
export async function setDailyConfigApi(data): Promise<any> {
  return await axios.post(`api/v1/workstation/config/daily`, data);
}
export async function getDailyConfigApi(): Promise<any> {
  return await axios.get(`api/v1/workstation/config/daily`);
}
// 工作台灵思配置
export async function getLinsiConfigApi(): Promise<any> {
  return await axios.get(`api/v1/workstation/config/linsight`);
}
export async function setLinsiConfigApi(data): Promise<any> {
  return await axios.post(`api/v1/workstation/config/linsight`, data);
}
// 工作台订阅配置
export async function getSubConfigApi(): Promise<any> {
  return await axios.get(`api/v1/workstation/config/subscription`);
}
export async function setSubConfigApi(data): Promise<any> {
  return await axios.post(`api/v1/workstation/config/subscription`, data);
}
// 工作台知识空间配置
export async function getKnowledgeConfigApi(): Promise<any> {
  return await axios.get(`api/v1/workstation/config/knowledge_space`);
}
export async function setKnowledgeConfigApi(data): Promise<any> {
  return await axios.post(`api/v1/workstation/config/knowledge_space`, data);
}
export async function getChatHistoryApi(chatId: string): Promise<any> {
  return await axios.get("/api/v1/session/chat/messages/" + chatId);
}

/***************************
 * ************ 溯源 ************
 */
// 分词
export async function splitWordApi(word: string, messageId: string): Promise<string[]> {
  return await axios.get(`/api/v1/qa/keyword?message_id=${messageId}`);
}

// 获取 chunks
export async function getSourceChunksApi(chatId: string, messageId: number, keys: string) {
  try {
    const chunks: any[] = await axios.post(`/api/v1/qa/chunk`, {
      chat_id: chatId,
      message_id: messageId,
      keys,
    });

    const fileMap = {};
    chunks.forEach((chunk) => {
      const list = fileMap[chunk.file_id];
      if (list) {
        fileMap[chunk.file_id].push(chunk);
      } else {
        fileMap[chunk.file_id] = [chunk];
      }
    });

    return Object.keys(fileMap)
      .map((fileId) => {
        const {
          file_id: id,
          source: fileName,
          preview_url: previewUrl,
          original_url: originUrl,
          ...other
        } = fileMap[fileId][0];

        const chunks = fileMap[fileId]
          .sort((a, b) => b.score - a.score)
          .map((chunk) => ({
            box: chunk.chunk_bboxes,
            score: chunk.score,
          }));
        const score = chunks[0].score;

        // 兼容后端历史逻辑；无权限条目可能没有可解析的扩展名
        let fileUrl = "";
        const rawName = fileName || "";
        let suffix = (rawName.split(".").pop() || "").toLowerCase();
        let isNew = false;
        if (["uns", "local"].includes(other.parse_type)) {
          fileUrl = other.chunk_bboxes ? previewUrl : originUrl;
          if (other.chunk_bboxes) {
            suffix = "pdf";
          }
        } else if (["etl4lm", "un_etl4lm", "mineru", "mineru_v4"].includes(other.parse_type)) {
          fileUrl = previewUrl || originUrl;
          isNew = true;
        }
        return { id, fileName, suffix, isNew, fileUrl, originUrl, chunks, ...other, score };
      })
      .sort((a, b) => b.score - a.score);
  } catch (error) {
    console.error(error);
    throw error;
  }
}

export async function updateKnowledge(data): Promise<any[]> {
  return await axios.post(`/api/v1/knowledge/update_knowledge`, data);
}

/**
 * Knowledge Base Upload
 */
export async function uploadFileApi({
  fileKey,
  knowledgeId,
  file,
  onProgress,
  onFinish,
  onFail,
  onAbort,
}: {
  fileKey: string;
  file: File;
  knowledgeId: string;
  onProgress?: (progressEvent: number) => void;
  onFail?: (error: any) => void;
  onFinish?: (response: any) => void;
  onAbort?: (abortCtlr: any) => void;
}): Promise<any> {
  // 创建新的控制器
  const abortCtlr = new AbortController();
  onAbort(abortCtlr);

  try {
    const formData = new FormData();
    formData.append(fileKey, file);

    let isFinished = false;

    const config = {
      headers: { "Content-Type": "multipart/form-data;charset=utf-8" },
      onUploadProgress: (progressEvent) => {
        const { loaded, total } = progressEvent;
        const progress = Math.min(99.99, (loaded * 100) / total);
        console.log(`Upload progress: ${file.name} ${progress}%`);
        // UI with the progress information here
        !isFinished && onProgress(progress);
      },
      signal: abortCtlr.signal,
    };
    const response = await axios.post(`/api/v1/knowledge/upload/${knowledgeId}`, formData, config);
    // 处理成功
    isFinished = true;
    onFinish(response);
  } catch (error) {
    if (error?.code === "ERR_CANCELED") {
      console.log("用户取消了上传");
    } else {
      onFail(error);
    }
  } finally {
    onAbort(null);
  }
}
