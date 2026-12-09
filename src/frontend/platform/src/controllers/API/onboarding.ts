import axios from "../request";

export type OnboardingStatus = "pending" | "skipped" | "completed";

export interface OnboardingState {
    status: OnboardingStatus;
    current_step: string | null;
}

/** Whitelisted system-config keys the guide edits; values as stored in the YAML. */
export type OnboardingSettings = Record<string, string | number | boolean | null>;

/** `silent` skips the shared error toast; the post-login redirect must never block on it. */
export async function getOnboardingState(silent = false): Promise<OnboardingState> {
    return await axios.get(`/api/v1/onboarding/state`, { silent });
}

export async function saveOnboardingState(state: OnboardingState): Promise<OnboardingState> {
    return await axios.put(`/api/v1/onboarding/state`, state);
}

/** Current values of the non-secret keys; secrets are write-only. */
export async function getOnboardingSettings(): Promise<OnboardingSettings> {
    return await axios.get(`/api/v1/onboarding/settings`);
}

export async function patchOnboardingSettings(updates: OnboardingSettings): Promise<void> {
    return await axios.patch(`/api/v1/onboarding/settings`, updates);
}

export interface SelfcheckRunSummary {
    id: number;
    status: string;
}

export interface SelfcheckReportItem {
    id: string;
    name: string;
    status: string;
    reason: string | null;
    fix_hint: string | null;
    ops_key: string | null;
    needs_ops: boolean;
}

export interface SelfcheckReport {
    domains: { domain: string; items: SelfcheckReportItem[] }[];
    ops_text: string;
}

/** Start a self-check run; `groups: []` runs the required checks only. 28201 rejects with `data.run_id`. */
export async function startSelfcheckRun(groups: string[]): Promise<{ run_id: number }> {
    return await axios.post(`/api/v1/selfcheck/runs`, { groups }, { showError: false });
}

export async function listSelfcheckRuns(): Promise<SelfcheckRunSummary[]> {
    return await axios.get(`/api/v1/selfcheck/runs`);
}

export async function getSelfcheckReport(runId: number): Promise<SelfcheckReport> {
    return await axios.get(`/api/v1/selfcheck/runs/${runId}/report`);
}
