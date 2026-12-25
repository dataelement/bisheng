// @ts-strict-ignore
import { JSEncrypt } from 'jsencrypt';
import { resolveUserAvatarUrl } from '@bisheng/identity';
import type { AxiosResponse } from 'axios';
import * as endpoints from './api-endpoints';
import * as config from '~/types/chat/config';
import request, { logoutBrowserSession, platformAuth } from '~/api/request';
import { getPlatformAdminPanelUrl } from '~/utils/platformAdminUrl';
import { canOpenPlatformAdminPanel, canOpenWorkbench } from '~/utils/platformAccess';
import type * as t from '~/types/chat/types';
import * as f from '~/types/chat/files';
import * as m from '~/types/chat/mutations';
import * as q from '~/types/chat/queries';

export function getUser(): Promise<t.TUser> {
  return request.get(endpoints.user()).then(res => {
    const {
      user_id,
      user_name,
      create_time,
      update_time,
      role,
      web_menu,
      avatar,
      menu_approval_mode,
      menu_approval_mode_workbench,
      menu_approval_mode_admin,
      is_department_admin,
      has_workbench: hbApi,
      has_admin_console: haApi,
    } = res.data;
    const wm = Array.isArray(web_menu) ? web_menu : [];
    const canWorkspace =
      hbApi
      ?? canOpenWorkbench({
        role,
        plugins: wm,
        is_department_admin: Boolean(is_department_admin),
      });
    const canManagement =
      haApi
      ?? canOpenPlatformAdminPanel({
        role,
        plugins: wm,
        is_department_admin: Boolean(is_department_admin),
      });
    if (role !== 'admin' && !canWorkspace) {
      if (!canManagement) {
        // No workspace or management access: sign out and return to the platform login.
        logout().catch(() => { });
        location.href = getPlatformAdminPanelUrl();
        return Promise.reject(new Error('no_permission'));
      }
      location.href = getPlatformAdminPanelUrl('error=90002');
    }
    // Management-only users are handled by WorkbenchAccessGuard with history fallback.
    return {
      "_id": user_id,
      tenant_id: res.data.leaf_tenant_id ?? res.data.tenant_id ?? 1,
      "name": user_name,
      "username": user_name,
      external_id: res.data.external_id ?? null,
      "email": user_name,
      "emailVerified": true,
      "avatar": resolveUserAvatarUrl(avatar, __APP_ENV__.BASE_URL) ?? "",
      "provider": "local",
      "role": role,
      "plugins": wm,
      "is_department_admin": Boolean(is_department_admin),
      is_global_super: res.data.is_global_super === true,
      is_child_admin: res.data.is_child_admin === true,
      // Legacy union flag (kept for back-compat) + per-area scopes. Scoped keys
      // fall back to the legacy flag for roles saved before the split.
      "menu_approval_mode": Boolean(menu_approval_mode),
      "menu_approval_mode_workbench": Boolean(menu_approval_mode_workbench ?? menu_approval_mode),
      "menu_approval_mode_admin": Boolean(menu_approval_mode_admin ?? menu_approval_mode),
      has_workbench: canWorkspace,
      has_admin_console: canManagement,
      "termsAccepted": false,
      "backupCodes": [],
      "refreshToken": [],
      "createdAt": create_time,
      "updatedAt": update_time,
      "id": user_id
    }
  });
}

export const login = async (payload: t.TLoginUser): Promise<t.TLoginResponse> => {
  const response = await request.get('/api/v1/user/public_key');
  const encrypt = new JSEncrypt();
  encrypt.setPublicKey(response.data.public_key);
  const password = encrypt.encrypt(payload.password);
  if (!password) throw new Error('Password encryption failed');
  await platformAuth.login({ user_name: payload.email, password });
  return { user: await getUser(), token: undefined };
};

export const logout = (): Promise<m.TLogoutResponse> => {
  return logoutBrowserSession().then(() => ({ message: '' }));
};

export const resendVerificationEmail = (
  payload: t.TResendVerificationEmail,
): Promise<t.VerifyEmailResponse> => {
  return request.post(endpoints.resendVerificationEmail(), payload);
};

/* Config */

export const getStartupConfig = (): Promise<config.TStartupConfig> => {
  // return request.get(endpoints.config());
  return Promise.resolve({
    "appTitle": "BISHENG",
    "socialLogins": [
      "github",
      "google",
      "discord",
      "openid",
      "facebook",
      "apple"
    ],
    "discordLoginEnabled": false,
    "facebookLoginEnabled": false,
    "githubLoginEnabled": false,
    "googleLoginEnabled": false,
    "appleLoginEnabled": false,
    "openidLoginEnabled": false,
    "openidLabel": "Continue with OpenID",
    "openidImageUrl": "",
    "serverDomain": "http://localhost:3080",
    "emailLoginEnabled": true,
    "registrationEnabled": true,
    "socialLoginEnabled": false,
    "emailEnabled": false,
    "passwordResetEnabled": false,
    "checkBalance": false,
    "showBirthdayIcon": false,
    "helpAndFaqURL": "",
    "interface": {
      "endpointsMenu": true,
      "modelSelect": true,
      "parameters": true,
      "presets": true,
      "sidePanel": true,
      "bookmarks": true,
      "prompts": true,
      "multiConvo": true,
      "agents": true,
      "temporaryChat": true,
      "runCode": true,
      "customWelcome": ""
    },
    "sharedLinksEnabled": true,
    "publicSharedLinksEnabled": true,
    "instanceProjectId": "67c96484a4e95437007d43eb",
    "ldap": {
      "enabled": false
    }
  })
};

export const getBishengConfig = (): Promise<config.BsConfig> => {
  return request.get(endpoints.bsConfig()).then(res => res.data);
};

export const getFileDownload = async (userId: string, file_id: string): Promise<AxiosResponse> => {
  return request.getResponse(`${endpoints.files()}/download/${userId}/${file_id}`, {
    responseType: 'blob',
    headers: {
      Accept: 'application/octet-stream',
    },
  });
};

export function deleteConversation(payload: t.TDeleteConversationRequest) {
  //todo: this should be a DELETE request
  return request.delete(endpoints.deleteConversation() + payload.conversationId);
}

export const listConversations = (
  params?: q.ConversationListParams,
): Promise<q.ConversationListResponse> => {
  // Assuming params has a pageNumber property
  const pageNumber = (params?.pageNumber ?? '1') || '1'; // Default to page 1 if not provided
  const isArchived = params?.isArchived ?? false; // Default to false if not provided
  const tags = params?.tags || []; // Default to an empty array if not provided
  return request.get(endpoints.conversations(pageNumber, isArchived, tags)).then(res => {
    const list = res.data
    console.log('list', list)
    return {
      conversations: list.map(conv => ({
        "conversationId": conv.chat_id,
        "createdAt": conv.create_time,
        "endpoint": "",
        "endpointType": "",
        "expiredAt": null,
        "files": [],
        "isArchived": false,
        "messages": [],
        "model": "",
        "resendFiles": true,
        "tags": [],
        "title": conv.name || conv.flow_name,
        "updatedAt": conv.update_time,
        "user": conv.user_id,
        "__v": 0,
        "_id": conv.chat_id,
        "flowId": conv.flow_id,
        "flowType": conv.flow_type
      })),
      pageNumber: pageNumber,
      pageSize: 40,
      pages: list.length === 40 ? Number(pageNumber) + 1 : pageNumber // Math.round(total / 40)
    }
  });
};

export function updateConversation(
  payload: t.TUpdateConversationRequest,
): Promise<t.TUpdateConversationResponse> {
  return request.post(endpoints.updateConversation(), {
    conversationId: payload.conversationId,
    flow_type: payload.flowType,
    name: payload.title
  });
}

export function genTitle(payload: m.TGenTitleRequest, version: 'v1' | 'v2' | 'v3' = 'v1'): Promise<m.TGenTitleResponse> {
  return request.post(endpoints.genTitle(version), payload).then(res => res.data);
}

export function verifyTwoFactorTemp(
  payload: t.TVerify2FATempRequest,
): Promise<t.TVerify2FATempResponse> {
  return request.post(endpoints.verifyTwoFactorTemp(), payload);
}
export async function getFilePathApi(file_id: string) {
  return request.get(`/api/v1/knowledge/file_share`, { params: { file_id } });
}
/**
 * Resolve a linsight workspace object key into a presigned MinIO link.
 *
 * `shareToken` is REQUIRED when the viewer is a share recipient: the endpoint
 * grants a non-owner only through the `share-token` header (backend
 * `linsight_file_download`). Callers normally let `resolveArtifactUrl` fill it
 * in from the route.
 *
 * `skip403Redirect` keeps a single unreachable file from ejecting the whole
 * document — the default 403 handling is `location.href = /c/new?error=11403`,
 * which reads as "this share link is dead" when only one preview failed.
 */
export function getLinsightFileDownloadApi(fileUrl: string, vid: string, shareToken?: string): Promise<f.TFile> {
  // _post spreads `config` AFTER its default headers, so a `headers` key here
  // replaces them wholesale — carry Content-Type along explicitly.
  const headers = {
    'Content-Type': 'application/json',
    ...(shareToken ? { 'share-token': shareToken } : {}),
  };
  return request.post(
    '/api/v1/linsight/workbench/file_download',
    { file_url: fileUrl, session_version_id: vid },
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- skip403Redirect is an ErrorOptions extra, not on AxiosRequestConfig
    { headers, skip403Redirect: true } as any,
  );
}

/** F111: result of the task-result slide preview endpoint. */
export interface LinsightFilePreviewResult {
  status: 'ready' | 'converting';
  /** Host-stripped signed URL of the cached PDF; present when status is 'ready'. */
  file_path?: string;
}

/**
 * F111: PDF preview of a task-generated .ppt/.pptx. The backend converts on first
 * open and caches the PDF; while another request is converting it answers
 * `converting` and the caller polls. Same access rule and headers as
 * getLinsightFileDownloadApi.
 */
export function getLinsightFilePreviewApi(
  fileUrl: string,
  vid: string,
  shareToken?: string,
): Promise<{ data: LinsightFilePreviewResult }> {
  const headers = {
    'Content-Type': 'application/json',
    ...(shareToken ? { 'share-token': shareToken } : {}),
  };
  return request.post(
    '/api/v1/linsight/workbench/file_preview',
    { file_url: fileUrl, session_version_id: vid },
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- skip403Redirect is an ErrorOptions extra, not on AxiosRequestConfig
    { headers, skip403Redirect: true } as any,
  );
}

/**
 * PDF preview of a .ppt/.pptx kept on a conversation (a deck of a direct answer,
 * which has no task version for getLinsightFilePreviewApi). Same `ready` /
 * `converting` contract. The share token lets a share-page reader in; errors
 * reject without a toast, the preview panel shows the failure itself.
 */
export function getConversationSlidesPreviewApi(
  conversationId: string,
  fileId: string,
  shareToken?: string,
): Promise<{ data: LinsightFilePreviewResult }> {
  const headers = shareToken ? { 'share-token': shareToken } : {};
  return request.post(
    `/api/v1/workstation/conversations/${encodeURIComponent(conversationId)}/files/${encodeURIComponent(fileId)}/slides-preview`,
    {},
    // eslint-disable-next-line @typescript-eslint/no-explicit-any -- skip403Redirect / showError are ErrorOptions extras, not on AxiosRequestConfig
    { headers, skip403Redirect: true, showError: false } as any,
  );
}
