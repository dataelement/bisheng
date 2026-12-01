/**
 * Which sentence a failed space-settings load deserves.
 *
 * Reading an external (WeKnora) space's settings requires the provider, and the
 * permission gate in front of it is `visible` — which a space administrator has
 * already passed. Answering "check your access permissions" for a provider
 * outage therefore sends people hunting for a grant that was never missing.
 *
 * Kept as a pure function so the decision is testable without a DOM.
 */

/** ProviderFeatureUnavailable — WeKnora is down, or its answer is unusable. */
export const PROVIDER_UNAVAILABLE = 18089;

/** SpacePermissionDeniedError — the real "you may not read this" answer. */
export const PERMISSION_DENIED = 18040;

export function settingsLoadErrorMessageKey(status: number | null | undefined): string {
    if (status === PROVIDER_UNAVAILABLE) return 'com_knowledge.provider_unavailable';
    if (status === PERMISSION_DENIED) return 'com_knowledge.provider_load_denied';
    // Unknown failure: say what happened, without claiming it is about access.
    return 'com_knowledge.provider_load_failed';
}
