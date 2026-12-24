import request from "@/controllers/request";

const path = "/api/v1/llm/privacy";

export type PrivacyAction = "mask" | "warn" | "block";
export type PrivacyRule = {
  kind: string;
  expression: string;
  mode: "regex" | "keyword";
  action: PrivacyAction;
  enabled: boolean;
};
export type PrivacySettings = {
  enabled: boolean;
  builtin: Record<string, Pick<PrivacyRule, "enabled" | "action">>;
  custom: PrivacyRule[];
};
export type PrivacyProfile = { rules: PrivacySettings; exemptions: Record<string, string> };
export type PrivacyAudit = {
  user_name?: string | null;
  tenant_name?: string | null;
  app_name?: string | null;
  model_name?: string | null;

  request_id: string;
  scene: string;
  model_id: number;
  tenant_id?: number;
  app_id?: string | null;
  user_id: number | null;
  create_time: string;
  sent: boolean;
  question_hits?: number;
  hits: { kind: string; action: PrivacyAction; length: number; preview: string; before?: string; after?: string; token?: string; role?: string; field?: number }[];
};

export async function getPrivacySettings(): Promise<PrivacyProfile> {
  return await request.get(`${path}/settings`);
}

export async function savePrivacySettings(rules: PrivacySettings, add_exemptions: string[], remove_exemptions: string[]): Promise<PrivacyProfile> {
  return await request.put(`${path}/settings`, { rules, add_exemptions, remove_exemptions });
}

export type PrivacyPreview = { text: string; blocked: boolean; kinds: string[]; counts?: Record<string, number> };

export async function previewPrivacy(rules: PrivacySettings, text: string, add_exemptions: string[], remove_exemptions: string[], signal?: AbortSignal): Promise<PrivacyPreview> {
  return await request.post(`${path}/preview`, { rules, text, add_exemptions, remove_exemptions }, { silent: true, signal });
}

export type AuditFilters = { days: number; action?: string; scene?: string; start?: string; end?: string; keyword?: string };
export type PrivacyReport = { items: PrivacyAudit[]; counts: Record<string, number>; types: Record<string, number> };

export async function getPrivacyAudit(filters: AuditFilters, offset = 0): Promise<PrivacyReport> {
  return await request.get(`${path}/audit`, { params: { ...filters, offset } });
}
