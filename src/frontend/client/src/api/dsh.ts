import request from './request';
import { parseDshLaunchBase } from '~/utils/dshLaunch';

import type { DshDownloadPolicy } from '@bisheng/api-client';

type Envelope<T> = { status_code: number; data: T };
export type DshBrowserConfig = DshDownloadPolicy & {
  enabled: boolean;
  management_enabled: boolean;
  credit_billing_enabled?: boolean;
  download_url: string | null;
  launch_url: string;
};
function unwrap<T>(result: Envelope<T>): T {
  if (result.status_code !== 200) throw new Error('DSH request failed');
  return result.data;
}
export async function getDshBrowserConfig(signal?: AbortSignal): Promise<DshBrowserConfig> {
  const config = unwrap(await request.get<Envelope<DshBrowserConfig>>('/api/v1/dsh/browser-config', { signal }));
  if (typeof config?.enabled !== 'boolean' || typeof config.management_enabled !== 'boolean') throw new Error('Invalid DSH configuration');
  if (config.download_url !== null) {
    const url = new URL(config.download_url);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('Invalid download URL');
  }
  const creditBillingEnabled = typeof config.credit_billing_enabled === 'boolean' ? config.credit_billing_enabled : config.enabled;
  return { ...config, credit_billing_enabled: creditBillingEnabled, launch_url: parseDshLaunchBase(config.launch_url) };
}
export type DshUsageMetrics = {
    message_count: number
    qa_count: number
    failed_count: number
    cancelled_count: number
    running_count: number
    usage_unknown_count: number
    recorded_usage_count: number
    missing_usage_count: number
    input_tokens: number | null
    output_tokens: number | null
    total_tokens: number | null
}

export type DshUsageTimeBucket = DshUsageMetrics & {
    start_at: string
    end_at: string
}

export type DshUsageTimeSummary = {
    start_at: string
    end_at: string
    timezone: 'Asia/Shanghai'
    granularity: 'hour' | 'day'
    totals: DshUsageMetrics
    points: DshUsageTimeBucket[]
}

export async function getDshUsageSummary(signal?: AbortSignal): Promise<DshUsageTimeSummary> {
  return unwrap(await request.get<Envelope<DshUsageTimeSummary>>('/api/v1/dsh/me/usage-summary', { signal }));
}


export type DshCredits = {
  remaining: string | null; limit: string; used: string | null; reset_at: string;
  billing_timezone?: string; unlimited?: boolean;
};
export async function getDshCredits(signal?: AbortSignal): Promise<DshCredits> {
  return unwrap(await request.get<Envelope<DshCredits>>('/api/v1/dsh/me/credits', { signal }));
}

/** Default model for new conversations; model ids are BISHENG LLM ids. */
export type DefaultModelState = {
  /** `mode: null` = follow the company default (no stored setting, or one set back to follow). */
  /** `display_name` is kept while the model is hidden, and null once it is deleted. */
  personal: { mode: 'model' | 'last' | null; model_id: number | null; display_name?: string | null; unavailable: boolean; version?: number };
  tenant: { model_id: number | null; display_name?: string | null; visible: boolean };
  /** `last`: use the local last pick, then the remaining fallbacks. */
  effective: { source: 'personal' | 'tenant' | 'last'; model_id: number | null };
};
/** `version`: the `personal.version` this change is based on; a newer save on the server wins. */
export type DefaultModelUpdate = ({ mode: 'model'; model_id: number } | { mode: 'last' | null }) & { version?: number };

// Bounded: a save must report failure (E9) rather than hang.
const DEFAULT_MODEL_TIMEOUT_MS = 15_000;
// Failures are handled where they surface (the chat falls back, settings shows its notice):
// no service-availability check (an offline poll would otherwise bring up the maintenance
// page over an unsent draft), no 403 redirect, no global error toast.
const DEFAULT_MODEL_REQUEST = {
  timeout: DEFAULT_MODEL_TIMEOUT_MS,
  skipMaintenance: true,
  skip403Redirect: true,
  showError: false,
};
export async function getDefaultModel(signal?: AbortSignal): Promise<DefaultModelState> {
  return unwrap(await request.get<Envelope<DefaultModelState>>('/api/v1/dsh/me/default-model', { signal, ...DEFAULT_MODEL_REQUEST }));
}
export async function saveDefaultModel(update: DefaultModelUpdate): Promise<DefaultModelState> {
  return unwrap(await request.put('/api/v1/dsh/me/default-model', update, DEFAULT_MODEL_REQUEST));
}
