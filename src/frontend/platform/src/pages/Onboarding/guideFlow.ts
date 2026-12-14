import { isApiError } from "@bisheng/api-client";
import type { OnboardingState } from "@/controllers/API/onboarding";

/** Step keys in guide order (AC-06); the key is what PUT /onboarding/state stores as current_step. */
export const STEP_KEYS = [
    "ops",
    "models",
    "default_models",
    "file_parsing",
    "code_exec",
    "security",
    "optional",
] as const;

export type StepKey = (typeof STEP_KEYS)[number];

export const RUN_IN_PROGRESS = 28201;

/** Step to open: the stored one, or the first step when it is unknown (AC-07). */
export function resumeIndex(state?: Pick<OnboardingState, "current_step"> | null): number {
    const index = STEP_KEYS.indexOf(state?.current_step as StepKey);
    return index < 0 ? 0 : index;
}

/** Step to open on entry: the one asked for in `?step=` when it is already reachable, else the resumed one. */
export function entryIndex(state: Pick<OnboardingState, "status" | "current_step">, wanted: string | null): number {
    const index = STEP_KEYS.indexOf(wanted as StepKey);
    return index >= 0 && index <= initialMaxStep(state) ? index : resumeIndex(state);
}

/** Models step gate (AC-09): one chat model and one embedding model answered successfully. */
export function modelsReady(servers: { models: { model_type: string; status: number; online: boolean }[] }[]): boolean {
    const ok = (type: string) =>
        servers.some((server) => server.models.some((m) => m.model_type === type && m.online && m.status === 0));
    return ok("llm") && ok("embedding");
}

/**
 * Whether "next" is blocked on this step. Only the models step has a gate (AC-09).
 * Default models, file parsing and code execution (AC-10..AC-12) show results but never block.
 */
export function nextBlocked(key: StepKey, modelsAreReady: boolean): boolean {
    return key === "models" && !modelsAreReady;
}

/** Furthest step the rail lets the admin open: every step after completion (AC-40), else the resumed one. */
export function initialMaxStep(state: Pick<OnboardingState, "status" | "current_step">): number {
    return state.status === "completed" ? STEP_KEYS.length - 1 : resumeIndex(state);
}

/**
 * Finish the guide (AC-15): mark it completed, then start the required checks.
 * If a run is already going (28201), return that run instead of failing.
 */
export async function finishGuide(deps: {
    save: (state: OnboardingState) => Promise<unknown>;
    start: (groups: string[]) => Promise<{ run_id: number }>;
}): Promise<number | null> {
    await deps.save({ status: "completed", current_step: STEP_KEYS[STEP_KEYS.length - 1] });
    try {
        return (await deps.start([])).run_id;
    } catch (error) {
        if (isApiError(error) && error.status_code === RUN_IN_PROGRESS) {
            const runId = (error.data as { run_id?: number } | undefined)?.run_id;
            return typeof runId === "number" ? runId : null;
        }
        throw error;
    }
}
