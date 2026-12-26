import request from "./request";

export interface NicknameProfile {
  user_id: number;
  user_name: string;
  external_id: string | null;
}

export async function updateNicknameApi(nickname: string): Promise<NicknameProfile> {
  const response: unknown = await request.patch('/api/v1/user/profile/nickname', { user_name: nickname });
  const envelope = response as { status_code?: number; data?: NicknameProfile } | null;
  if (Number(envelope?.status_code) !== 200 || typeof envelope?.data?.user_name !== 'string' ||
      !Number.isSafeInteger(envelope.data.user_id) || envelope.data.user_id <= 0 ||
      (envelope.data.external_id !== null && typeof envelope.data.external_id !== 'string')) {
    throw new Error('Invalid nickname update response');
  }
  return envelope.data;
}

/**
 * 修改密码（复用后端已有 /user/change_password）
 * @param oldPassword 原密码
 * @param newPassword 新密码
 */
function normalizeApiStatusCode(res: any): number | undefined {
  const raw = res?.status_code ?? res?.code;
  if (raw === undefined || raw === null) return undefined;
  const n = typeof raw === "string" ? parseInt(raw, 10) : Number(raw);
  return Number.isNaN(n) ? undefined : n;
}

export async function updatePasswordApi(data: {
  oldPassword: string;
  newPassword: string;
}): Promise<any> {
  const res: any = await request.post(`/api/v1/user/change_password`, {
    password: data.oldPassword,
    new_password: data.newPassword,
  });
  const code = normalizeApiStatusCode(res);
  if (code !== undefined && code !== 200) {
    const msg = String(res?.status_message ?? res?.message ?? "").trim();
    const err = new Error(msg || "change_password_failed");
    (err as any).statusCode = code;
    (err as any).apiResponse = res;
    throw err;
  }
  return res;
}

/**
 * 上传用户头像文件，并由后端生成可访问的 MinIO 预签名 URL
 * POST /api/v1/user/avatar (multipart/form-data)
 */
export async function uploadUserAvatarFileApi(file: File): Promise<{ avatar: string }> {
  const formData = new FormData();
  formData.append("file", file);

  const response = await request.postMultiPart(`/api/v1/user/avatar`, formData) as {
    avatar?: unknown;
    data?: { avatar?: unknown; data?: { avatar?: unknown } };
  } | null | undefined;
  const avatar = response?.data?.avatar ?? response?.data?.data?.avatar ?? response?.avatar;
  return { avatar: typeof avatar === "string" ? avatar : "" };
}

/**
 * 获取密码加密用的公钥
 */
export async function getPublicKeyApi(): Promise<{ public_key: string }> {
  const resp: any = await request.get(`/api/v1/user/public_key`);
  // 后端返回的是 { status_code, status_message, data: { public_key } }
  return resp?.data ?? resp;
}
