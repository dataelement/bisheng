import axios from "../request";

// ============ F035 Track D/I: tenant custom skill management ============

export interface SkillBrief {
  id: number;
  name: string;
  display_name: string;
  description: string;
  enabled: boolean;
  // Preselected in the end-user picker of every new conversation
  default_checked: boolean;
  /** F005: hidden from users and loaded in every chat while the skill is enabled. */
  auto_enabled?: boolean;
  /** Derived from the two flags by the backend; absent on older servers. */
  usage_mode?: SkillUsageMode;
  recommended?: boolean;
  source: 'manual' | 'sop_migrated';
  create_time?: string;
  update_time?: string;
}

export type SkillUsageMode = 'optional' | 'default' | 'auto';

export interface SkillUsageModeResult {
  ok: boolean;
  usage_mode: SkillUsageMode;
  default_checked: boolean;
  auto_enabled: boolean;
  recommendation_cleared: boolean;
}

export interface SkillFileEntry {
  path: string;
  size: number;
}

export interface SkillDetail extends SkillBrief {
  preview: string;
  source_text: string;
  files: SkillFileEntry[];
  // Import-time only: original frontmatter name when the backend auto-normalized
  // it to a spec-legal skill ID (e.g. "Presentations" -> "presentations").
  normalized_from?: string | null;
}

export interface SkillPage {
  data: SkillBrief[];
  total: number;
}

export interface SkillFormPayload {
  display_name: string;
  name: string;
  description: string;
  content: string;
}

export interface SkillUploadLimit {
  max_size_bytes: number;
  max_size_mb: number;
  max_unpacked_bytes: number;
  max_unpacked_mb: number;
}

const SKILL_BASE = '/api/v1/linsight/skill';

// Business-error responses are handled by callers (silent mode) so validation
// copy can be localized; see mapSkillError in the skill components.
export const skillApi = {
  /** Effective caps from 系统配置 (linsight.skill_upload_max_size_mb /
   *  skill_unpacked_max_size_mb); the dialog pre-checks the upload cap and quotes both,
   *  so its copy and the server agree on the numbers. */
  getUploadLimit: (): Promise<SkillUploadLimit> => {
    return axios.get(`${SKILL_BASE}/upload-limit`);
  },

  getSkillList: (params: { keyword?: string; enabled?: boolean; page?: number; page_size?: number }): Promise<SkillPage> => {
    return axios.get(SKILL_BASE, { params });
  },

  getSkillDetail: (name: string): Promise<SkillDetail> => {
    return axios.get(`${SKILL_BASE}/${encodeURIComponent(name)}`);
  },

  getSkillFile: (name: string, path: string): Promise<{ path: string; content: string }> => {
    return axios.get(`${SKILL_BASE}/${encodeURIComponent(name)}/file`, { params: { path } });
  },

  createSkillForm: (data: SkillFormPayload): Promise<SkillDetail> => {
    const form = new FormData();
    Object.entries(data).forEach(([k, v]) => form.append(k, v));
    return axios.post(SKILL_BASE, form, { silent: true });
  },

  createSkillUpload: (file: File): Promise<SkillDetail> => {
    const form = new FormData();
    form.append('file', file);
    return axios.post(SKILL_BASE, form, { silent: true });
  },

  // Import a skill from a public GitHub directory URL (must contain SKILL.md at root).
  importSkillFromGithub: (url: string): Promise<SkillDetail> => {
    return axios.post(`${SKILL_BASE}/import-github`, { url }, { silent: true });
  },

  // Import a skill from a public Gitee directory URL (must contain SKILL.md at root).
  importSkillFromGitee: (url: string): Promise<SkillDetail> => {
    return axios.post(`${SKILL_BASE}/import-gitee`, { url }, { silent: true });
  },

  updateSkillForm: (name: string, data: SkillFormPayload): Promise<SkillDetail> => {
    const form = new FormData();
    Object.entries(data).forEach(([k, v]) => form.append(k, v));
    return axios.put(`${SKILL_BASE}/${encodeURIComponent(name)}`, form, { silent: true });
  },

  setSkillRecommended: (name: string, recommended: boolean): Promise<{ ok: boolean }> => {
    return axios.patch(`${SKILL_BASE}/${encodeURIComponent(name)}/recommended`, { recommended }, { silent: true });
  },

  setSkillStatus: (name: string, enabled: boolean): Promise<{ recommendation_cleared: boolean }> => {
    return axios.patch(`${SKILL_BASE}/${encodeURIComponent(name)}/status`, { enabled });
  },

  // Errors are shown by the caller after it rolls the row back.
  setSkillUsageMode: (name: string, usageMode: SkillUsageMode): Promise<SkillUsageModeResult> => {
    return axios.patch(`${SKILL_BASE}/${encodeURIComponent(name)}/usage-mode`, { usage_mode: usageMode }, { silent: true });
  },

  deleteSkill: (name: string) => {
    return axios.delete(`${SKILL_BASE}/${encodeURIComponent(name)}`);
  },

  slugify: (text: string): Promise<{ slug: string }> => {
    return axios.get(`${SKILL_BASE}/slugify`, { params: { text } });
  },
};
