import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LoginPage } from './login';
import { normalizeTrialRequestUrl } from '@/utils/trialRequestUrl';

const mocks = vi.hoisted(() => ({
    appConfig: { saasTenantRequestEnabled: false, saasTenantRequestUrl: '', multiTenantEnabled: false, isPro: false, register: false } as Record<string, unknown>,
    captcha: vi.fn(),
    encrypt: vi.fn(),
    navigate: vi.fn(),
}));
vi.mock('@/controllers/API/user', () => ({ loginApi: vi.fn(), getCaptchaApi: mocks.captcha }));
vi.mock('@/controllers/API/pro', () => ({ getSSOurlApi: () => Promise.resolve({}), ldapLoginApi: vi.fn() }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn(), platformAuth: { initialize: vi.fn() } }));
vi.mock('@/contexts/locationContext', async () => ({ locationContext: (await import('react')).createContext({ appConfig: mocks.appConfig }) }));
vi.mock('@/utils/loginReturnTo', () => ({ getLoginReturnTo: () => null }));
vi.mock('@/utils/workspaceUrl', () => ({ getWorkspaceClientUrl: () => '/workspace/' }));
vi.mock('./utils', () => ({ handleEncrypt: mocks.encrypt, handleLdapEncrypt: mocks.encrypt }));
vi.mock('./loginBridge', () => ({ default: () => null }));
vi.mock('./RegistrationForm', () => ({ RegistrationForm: () => null }));
vi.mock('react-router-dom', async () => ({ ...await vi.importActual('react-router-dom'), useNavigate: () => mocks.navigate }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }) }));
vi.mock('@bisheng/ui', async () => ({ ...await vi.importActual('@bisheng/ui'), toast: { show: vi.fn() } }));

const TRIAL_LINK = 'login.saasTrialRequest';
const FORM_URL = 'https://example.feishu.cn/share/base/shrTrial';

beforeEach(() => {
    vi.clearAllMocks();
    mocks.captcha.mockResolvedValue({ captcha_key: 'captcha', user_capthca: false });
    mocks.encrypt.mockResolvedValue('encrypted');
    mocks.appConfig.saasTenantRequestEnabled = false;
    mocks.appConfig.saasTenantRequestUrl = '';
    mocks.appConfig.multiTenantEnabled = false;
});
afterEach(() => { cleanup(); });

it('shows the trial-request entry when the switch is on, a form url is configured and multi-tenant is on', async () => {
    mocks.appConfig.saasTenantRequestEnabled = true;
    mocks.appConfig.saasTenantRequestUrl = FORM_URL;
    mocks.appConfig.multiTenantEnabled = true;
    render(<MemoryRouter><LoginPage forceLocal /></MemoryRouter>);
    const link = await screen.findByRole('link', { name: TRIAL_LINK });
    expect(link).toHaveAttribute('href', FORM_URL);
    expect(link).toHaveAttribute('target', '_blank');
});
it('hides the trial-request entry when the switch is off', async () => {
    mocks.appConfig.saasTenantRequestEnabled = false;
    mocks.appConfig.saasTenantRequestUrl = FORM_URL;
    mocks.appConfig.multiTenantEnabled = true;
    render(<MemoryRouter><LoginPage forceLocal /></MemoryRouter>);
    await screen.findByRole('button', { name: 'login.loginButton' });
    expect(screen.queryByRole('link', { name: TRIAL_LINK })).toBeNull();
});
it('hides the trial-request entry when no form url is configured', async () => {
    mocks.appConfig.saasTenantRequestEnabled = true;
    mocks.appConfig.multiTenantEnabled = true;
    render(<MemoryRouter><LoginPage forceLocal /></MemoryRouter>);
    await screen.findByRole('button', { name: 'login.loginButton' });
    expect(screen.queryByRole('link', { name: TRIAL_LINK })).toBeNull();
});
it('hides the trial-request entry when multi-tenant is disabled', async () => {
    mocks.appConfig.saasTenantRequestEnabled = true;
    mocks.appConfig.saasTenantRequestUrl = FORM_URL;
    render(<MemoryRouter><LoginPage forceLocal /></MemoryRouter>);
    await screen.findByRole('button', { name: 'login.loginButton' });
    expect(screen.queryByRole('link', { name: TRIAL_LINK })).toBeNull();
});

it('accepts only absolute http(s) trial-request links', () => {
    expect(normalizeTrialRequestUrl(FORM_URL)).toBe(FORM_URL);
    expect(normalizeTrialRequestUrl(`  ${FORM_URL}  `)).toBe(FORM_URL);
    expect(normalizeTrialRequestUrl('')).toBe('');
    expect(normalizeTrialRequestUrl(undefined)).toBe('');
    expect(normalizeTrialRequestUrl('/login')).toBe('');
    expect(normalizeTrialRequestUrl('javascript:alert(1)')).toBe('');
    expect(normalizeTrialRequestUrl('ftp://example.com/form')).toBe('');
    expect(normalizeTrialRequestUrl('http://')).toBe('');
    expect(normalizeTrialRequestUrl('not a url')).toBe('');
});
