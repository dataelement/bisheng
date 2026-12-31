import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AppCenter } from './AppCenter';

const mocks = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn(), reload: vi.fn(), t: (key: string) => key }));
vi.mock('@/controllers/API', () => ({ getDailyConfigApi: mocks.get, setDailyConfigApi: mocks.save }));
vi.mock('@/controllers/request', () => ({ handleUiRequest: (handler: () => unknown) => handler, showApiError: vi.fn() }));
vi.mock('@/contexts/locationContext', async () => {
    const { createContext } = await import('react');
    return { locationContext: createContext({ reloadConfig: mocks.reload }) };
});
vi.mock('i18next', () => ({ default: { loadLanguages: async () => undefined, getFixedT: () => (key: string) => key } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('./ConfigInheritanceBanner', () => ({ default: () => null, resolveConfigEnvelope: (data: unknown) => ({ data, meta: {} }) }));

describe('menu name saving', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        mocks.get.mockResolvedValue({ appCenterMenuDisplayName: 'Apps', applicationCenterWelcomeMessage: 'Before', homeMenuDisplayName: 'Home' });
        mocks.save.mockResolvedValue(true);
    });

    it('keeps business settings editable without writing a menu name', async () => {
        render(<AppCenter />);
        const input = await screen.findByDisplayValue('Before');
        expect(screen.queryByRole('textbox', { name: 'chatConfig.menuDisplayName' })).toBeNull();
        fireEvent.change(input, { target: { value: 'After' } });
        fireEvent.click(screen.getByRole('button', { name: 'save' }));
        await waitFor(() => expect(mocks.save).toHaveBeenCalledTimes(1));
        const payload = mocks.save.mock.calls[0][0];
        expect(payload).toMatchObject({ applicationCenterWelcomeMessage: 'After', homeMenuDisplayName: 'Home' });
        expect(payload).not.toHaveProperty('appCenterMenuDisplayName');
    });
});
