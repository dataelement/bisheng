// Default model feature (features/v3.2.0-alpha1/002-default-model): AC-23.
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { useChatModelSelection } from './hooks/useChatModelSelection';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { getDefaultModel, type DefaultModelState } from '~/api/dsh';
import { DefaultModelNotice } from './DefaultModelNotice';

jest.mock('~/api/dsh', () => ({ getDefaultModel: jest.fn(), saveDefaultModel: jest.fn() }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'u1' } }) }));
jest.mock('~/hooks/useLocalize', () => ({
    __esModule: true,
    default: () => (key: string, options?: Record<string, string>) =>
        options ? `${key}:${Object.values(options).join(',')}` : key,
}));

const OPTIONS = [{ id: 3, displayName: 'Alpha' }, { id: 6, displayName: 'Beta' }];
const followCompany: DefaultModelState = {
    personal: { mode: null, model_id: null, unavailable: false },
    tenant: { model_id: 6, visible: true },
    effective: { source: 'tenant', model_id: 6 },
};

function show(state: DefaultModelState, modelId: number) {
    jest.mocked(getDefaultModel).mockResolvedValue(state);
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false } },
        logger: { log: () => undefined, warn: () => undefined, error: () => undefined },
    });
    render(
        <QueryClientProvider client={client}>
            <DefaultModelNotice modelId={modelId} options={OPTIONS}><span>picker</span></DefaultModelNotice>
        </QueryClientProvider>,
    );
}

beforeEach(() => localStorage.clear());

it('explains the company default once after the upgrade, next to the picker', async () => {
    localStorage.setItem('bs:u1:chatModel', '3');
    show(followCompany, 6);
    expect(screen.getByText('picker')).toBeInTheDocument();
    expect(await screen.findByText('defaultModel.upgradeNotice:Beta')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'defaultModel.gotIt' }));
    await waitFor(() => expect(screen.queryByText('defaultModel.upgradeNotice:Beta')).not.toBeInTheDocument());
    expect(localStorage.getItem('bs:u1:defaultModelNotice')).toBe('1');
});

it('stays dismissed', async () => {
    localStorage.setItem('bs:u1:chatModel', '3');
    localStorage.setItem('bs:u1:defaultModelNotice', '1');
    show(followCompany, 6);
    await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText('defaultModel.upgradeNotice:Beta')).not.toBeInTheDocument();
});

it.each([
    ['the last pick is the same model', '6', followCompany, 6],
    ['there is no last pick', null, followCompany, 6],
    ['the employee explicitly chose to follow the company', '3', { ...followCompany, personal: { ...followCompany.personal, version: 2 } }, 6],
    ['the employee chose a default', '3', { ...followCompany, personal: { mode: 'model', model_id: 6, unavailable: false }, effective: { source: 'personal', model_id: 6 } }, 6],
    ['the composer is not on the company default', '3', followCompany, 3],
] as const)('does not show the notice when %s', async (_case, last, state, modelId) => {
    if (last) localStorage.setItem('bs:u1:chatModel', last);
    show(state as DefaultModelState, modelId);
    await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByText(/defaultModel.upgradeNotice/)).not.toBeInTheDocument();
});

it('also explains the change when the last pick is no longer offered', async () => {
    localStorage.setItem('bs:u1:chatModel', '99');
    show(followCompany, 6);
    expect(await screen.findByText('defaultModel.upgradeNotice:Beta')).toBeInTheDocument();
});

it('still explains a late company default after resolving without the retired last pick', async () => {
    localStorage.setItem('bs:u1:chatModel', '99');
    let finish: (state: DefaultModelState) => void = () => undefined;
    jest.mocked(getDefaultModel).mockImplementation(() => new Promise((resolve) => { finish = resolve; }));
    function Draft() {
        const [modelId, setModelId] = useState(0);
        useChatModelSelection({
            conversationId: 'new', draftIdentity: 'notice', bsConfig: { models: OPTIONS } as never,
            user: { id: 'u1' } as never, modelMode: 'daily', adminDefaultModelId: '3', taskConversationModelId: null,
            setChatModel: (value) => { if (typeof value !== 'function') setModelId(value.id); },
        });
        return <DefaultModelNotice modelId={modelId} options={OPTIONS}><span>chosen {modelId}</span></DefaultModelNotice>;
    }
    render(<QueryClientProvider client={new QueryClient()}><Draft /></QueryClientProvider>);
    expect(await screen.findByText('chosen 3')).toBeInTheDocument();
    await act(async () => { finish(followCompany); });
    expect(await screen.findByText('defaultModel.upgradeNotice:Beta')).toBeInTheDocument();
});

// Codex review (minimal plan, P2): the notice may open while the employee is typing.
it('leaves the focus in the input box when it opens', async () => {
    localStorage.setItem('bs:u1:chatModel', '3');
    jest.mocked(getDefaultModel).mockResolvedValue(followCompany);
    const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
    render(
        <QueryClientProvider client={client}>
            <textarea aria-label="composer" />
            <DefaultModelNotice modelId={6} options={OPTIONS}><span>picker</span></DefaultModelNotice>
        </QueryClientProvider>,
    );
    const composer = screen.getByRole('textbox', { name: 'composer' });
    composer.focus();
    expect(await screen.findByText('defaultModel.upgradeNotice:Beta')).toBeInTheDocument();
    expect(document.activeElement).toBe(composer);
});
