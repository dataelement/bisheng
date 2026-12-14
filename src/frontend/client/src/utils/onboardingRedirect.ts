import { getOnboardingStatusApi, type OnboardingStatus } from '~/api/onboarding';
import { getPlatformAdminPanelUrl } from './platformAdminUrl';

/** The platform's guide page, resolved next to its admin entry (same origin and base path). */
export function getPlatformOnboardingUrl(): string {
  return new URL('onboarding', getPlatformAdminPanelUrl().replace(/\/+$/, '')).href;
}

/**
 * AC-01: send a global super admin whose guide is still pending to the platform
 * guide. Call it once per login (AuthContext does so when the auth-state
 * sentinel changes), so a super admin who comes back to the workspace is not
 * sent away again. Everyone else never calls the super-admin-only endpoint.
 */
export async function redirectToOnboardingIfPending(
  user: { is_global_super?: boolean } | null | undefined,
  fetchStatus: () => Promise<OnboardingStatus | null> = getOnboardingStatusApi,
): Promise<boolean> {
  if (user?.is_global_super !== true) return false;
  if ((await fetchStatus()) !== 'pending') return false;
  window.location.href = getPlatformOnboardingUrl();
  return true;
}
