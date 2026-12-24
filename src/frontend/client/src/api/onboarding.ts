import request from './request';

export type OnboardingStatus = 'pending' | 'skipped' | 'completed';

/**
 * Read the first-run guide state. Global super admin only: anyone else gets
 * 28202, and every failure resolves to null so the caller stays silent.
 */
export async function getOnboardingStatusApi(): Promise<OnboardingStatus | null> {
  try {
    const resp: { status_code?: number; data?: { status?: OnboardingStatus } } =
      await request.get('/api/v1/onboarding/state');
    return resp?.status_code === 200 ? resp.data?.status ?? null : null;
  } catch {
    return null;
  }
}
