import { getPlatformOnboardingUrl, redirectToOnboardingIfPending } from './onboardingRedirect';

const ORIGIN = 'http://localhost:3080';
const env = globalThis as unknown as { __APP_ENV__: Record<string, string> };

function stubLocation() {
  const stub = { origin: ORIGIN, href: `${ORIGIN}/workspace/c/new` };
  Object.defineProperty(window, 'location', { value: stub, writable: true, configurable: true });
  return stub;
}

beforeEach(() => {
  env.__APP_ENV__ = { BASE_URL: '/workspace', BISHENG_HOST: '/admin' };
});

describe('getPlatformOnboardingUrl', () => {
  it('sits next to the admin entry on the current origin', () => {
    stubLocation();
    expect(getPlatformOnboardingUrl()).toBe(`${ORIGIN}/onboarding`);
  });

  it('uses the platform public origin for cross-domain deployments', () => {
    stubLocation();
    env.__APP_ENV__.PLATFORM_ORIGIN = 'https://admin.example.com/';
    expect(getPlatformOnboardingUrl()).toBe('https://admin.example.com/onboarding');
  });
});

describe('redirectToOnboardingIfPending', () => {
  it('never asks for the guide state for users who are not global super admins', async () => {
    const loc = stubLocation();
    const fetchStatus = jest.fn();
    for (const user of [undefined, { is_global_super: false }, {}]) {
      expect(await redirectToOnboardingIfPending(user, fetchStatus)).toBe(false);
    }
    expect(fetchStatus).not.toHaveBeenCalled();
    expect(loc.href).toBe(`${ORIGIN}/workspace/c/new`);
  });

  it('sends a global super admin with a pending guide to the platform guide', async () => {
    const loc = stubLocation();
    const done = await redirectToOnboardingIfPending({ is_global_super: true }, async () => 'pending');
    expect(done).toBe(true);
    expect(loc.href).toBe(`${ORIGIN}/onboarding`);
  });

  it.each(['skipped', 'completed', null] as const)('stays put when the guide state is %s', async (status) => {
    const loc = stubLocation();
    expect(await redirectToOnboardingIfPending({ is_global_super: true }, async () => status)).toBe(false);
    expect(loc.href).toBe(`${ORIGIN}/workspace/c/new`);
  });
});
