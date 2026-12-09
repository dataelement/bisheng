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

/** One inline check result; title, reason and fix hint are Chinese-only backend copy. */
export interface InlineCheckResult {
    id: string;
    title: string;
    status: "pass" | "fail" | "ops" | "skip" | "disabled";
    reason: string | null;
    fix_hint: string | null;
    ops_key: string | null;
}

/** Step 1: the deployment-file probes, run inline (no self-check run is created). */
export async function runEnvChecks(): Promise<InlineCheckResult[]> {
    return await axios.post(`/api/v1/onboarding/env-checks`);
}

/** Step 7: test OnlyOffice or the information service after saving it. */
export async function runCapabilityCheck(name: "office" | "information"): Promise<InlineCheckResult[]> {
    return await axios.post(`/api/v1/onboarding/capability-checks/${name}`);
}

export interface ParseTestResult {
    success: boolean;
    provider: string;
    text?: string;
    reason?: string;
}

/** Step 4: parse the built-in sample file with the saved parsing service. */
export async function runParseTest(): Promise<ParseTestResult> {
    return await axios.post(`/api/v1/onboarding/parse-test`);
}

/** Start a self-check run; `groups: []` runs the required checks only. 28201 rejects with `data.run_id`. */
export async function startSelfcheckRun(groups: string[]): Promise<{ run_id: number }> {
    return await axios.post(`/api/v1/selfcheck/runs`, { groups }, { showError: false });
}
