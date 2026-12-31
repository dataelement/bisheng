import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { forwardRef, useImperativeHandle } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import KnowledgeSpace from './KnowledgeSpace';
import Subscribe from './Subscribe';

const mocks = vi.hoisted(() => ({
    appConfig: { isPro: false },
    policySave: vi.fn(),
    getConfig: vi.fn(),
    setConfig: vi.fn(),
    // A stable t: the pages refetch config whenever t changes identity.
    t: (key: string) => key,
}));

vi.mock('@/controllers/API', () => ({
    getSubConfigApi: mocks.getConfig,
    setSubConfigApi: mocks.setConfig,
    getKnowledgeConfigApi: mocks.getConfig,
    setKnowledgeConfigApi: mocks.setConfig,
}));
vi.mock('@/controllers/API/departmentKnowledgeSpace', () => ({ getDepartmentKnowledgeSpacesApi: vi.fn() }));
vi.mock('@/controllers/request', () => ({ handleUiRequest: (handler: () => unknown) => handler, showApiError: vi.fn() }));
vi.mock('@/contexts/locationContext', async () => {
    const { createContext } = await import('react');
    return {
        locationContext: createContext({
            get appConfig() {
                return mocks.appConfig;
            },
            reloadConfig: vi.fn(),
        }),
    };
});
vi.mock('@/contexts/userContext', async () => ({ userContext: (await import('react')).createContext({ user: {} }) }));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('i18next', () => ({ default: { loadLanguages: async () => undefined, getFixedT: () => (key: string) => key } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('./ConfigInheritanceBanner', () => ({ default: () => null, resolveConfigEnvelope: (data: unknown) => ({ data, meta: {} }) }));
vi.mock('./Preview', () => ({ default: () => null }));
vi.mock('./KnowledgeSpaceTagLibrarySection', () => ({ default: () => null }));
vi.mock('./DepartmentKnowledgeSpaceManagerDialog', () => ({ DepartmentKnowledgeSpaceManagerDialog: () => null }));

function mockPolicy() {
    return forwardRef(function MockPolicy(_, ref) {
        useImperativeHandle(ref, () => ({ save: mocks.policySave }));
        return <div>sensitive-policy</div>;
    });
}
vi.mock('./SubscriptionSensitivePolicy', () => ({ SubscriptionSensitivePolicy: mockPolicy() }));
vi.mock('./KnowledgeSpaceSensitivePolicy', () => ({ KnowledgeSpaceSensitivePolicy: mockPolicy() }));

describe.each([
    ['Subscribe', Subscribe],
    ['KnowledgeSpace', KnowledgeSpace],
])('%s sensitive word policy edition gate', (_name, Page) => {
    beforeEach(() => {
        vi.clearAllMocks();
        mocks.getConfig.mockResolvedValue({ feedback_tips: 'tips' });
        mocks.setConfig.mockResolvedValue(true);
        mocks.policySave.mockResolvedValue(false);
    });

    async function renderAndSave() {
        render(<Page />);
        await waitFor(() => expect(mocks.getConfig).toHaveBeenCalled());
        fireEvent.click(screen.getByRole('button', { name: 'save' }));
    }

    it('open source hides the policy and saves without its validation', async () => {
        mocks.appConfig = { isPro: false };
        await renderAndSave();
        await waitFor(() => expect(mocks.setConfig).toHaveBeenCalled());
        expect(screen.queryByRole('textbox', { name: 'chatConfig.menuDisplayName' })).toBeNull();
        expect(mocks.setConfig.mock.calls[0][0]).not.toHaveProperty('menu_display_name');
        expect(screen.queryByText('sensitive-policy')).not.toBeInTheDocument();
        expect(mocks.policySave).not.toHaveBeenCalled();
    });

    it('commercial shows the policy and a failed policy save blocks the page save', async () => {
        mocks.appConfig = { isPro: true };
        await renderAndSave();
        await waitFor(() => expect(mocks.policySave).toHaveBeenCalled());
        expect(screen.getByText('sensitive-policy')).toBeInTheDocument();
        expect(mocks.setConfig).not.toHaveBeenCalled();
    });
});
