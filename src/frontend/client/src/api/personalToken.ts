import request from "./request";

interface ApiEnvelope<T> {
  status_code: number;
  data: T;
}

export interface PersonalTokenItem {
  id: number;
  name: string;
  key_mask: string;
  scopes: string[];
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  is_valid: boolean;
  create_time: string | null;
}

export type PersonalTokenDataScope = "all_visible" | "personal_only";

export interface PersonalTokenStatus {
  enabled: boolean;
  token: PersonalTokenItem | null;
  holder_is_admin: boolean;
  data_scope: PersonalTokenDataScope;
  ttl_days: number;
}

export interface PersonalTokenIssued extends PersonalTokenItem {
  plaintext: string;
  holder_is_admin: boolean;
}

export interface PersonalTokenInstallPrompt {
  prompt: string;
  skill_pack_url: string;
}

function dataOf<T>(response: ApiEnvelope<T>): T {
  return response.data;
}

type RequestErrorOptions = NonNullable<Parameters<typeof request.get>[1]>;

const rejectBusinessErrors: RequestErrorOptions = { skip403Redirect: true };

export function getPersonalTokenGuideUrls(origin: string) {
  return {
    skillPackUrl: new URL(
      "/api/v1/open-api/skill-packs/knowledge-search",
      origin,
    ).href,
    tokenPageUrl: new URL("/workspace/settings/ai-access?connect=1", origin).href,
  };
}

export async function getPersonalTokenStatusApi(): Promise<PersonalTokenStatus> {
  return dataOf(
    await request.get<ApiEnvelope<PersonalTokenStatus>>(
      "/api/v1/me/api-token",
      rejectBusinessErrors,
    ),
  );
}

export async function issuePersonalTokenApi(): Promise<PersonalTokenIssued> {
  return dataOf(await request.post("/api/v1/me/api-token", undefined, rejectBusinessErrors));
}

export async function deletePersonalTokenApi(): Promise<{ revoked: number }> {
  return dataOf(
    await request.delete<ApiEnvelope<{ revoked: number }>>(
      "/api/v1/me/api-token",
      rejectBusinessErrors,
    ),
  );
}

export async function getPersonalTokenInstallPromptApi(): Promise<PersonalTokenInstallPrompt> {
  return dataOf(
    await request.get<ApiEnvelope<PersonalTokenInstallPrompt>>(
      "/api/v1/me/api-token/install-prompt",
      rejectBusinessErrors,
    ),
  );
}

// The MCP slot: a token an external connector issues on the employee's behalf
// (Qwen Office). It lives beside the self-signed token instead of replacing
// it, so the two are read and revoked independently.

export async function getMcpTokenStatusApi(): Promise<PersonalTokenStatus> {
  return dataOf(
    await request.get<ApiEnvelope<PersonalTokenStatus>>(
      "/api/v1/me/mcp-token",
      rejectBusinessErrors,
    ),
  );
}

export async function deleteMcpTokenApi(): Promise<{ revoked: number }> {
  return dataOf(
    await request.delete<ApiEnvelope<{ revoked: number }>>(
      "/api/v1/me/mcp-token",
      rejectBusinessErrors,
    ),
  );
}
