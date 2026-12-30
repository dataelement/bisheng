// Default model feature (features/v3.2.0-alpha1/002-default-model): AC-22.
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { getDefaultModel, saveDefaultModel, type DefaultModelState } from '~/api/dsh';
import { DefaultModelSetting } from './DefaultModelSetting';

jest.mock('~/api/dsh', () => ({ getDefaultModel: jest.fn(), saveDefaultModel: jest.fn() }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'u1' } }) }));
jest.mock('~/hooks', () => ({
    useLocalize: () => (key: string, options?: Record<string, string>) =>
        options ? `${key}:${Object.values(options).join(',')}` : key,
}));
let mockListFailed = false;
let mockWorkbenchFailed = false;
let mockWorkbench: { models: { id: number }[] } | undefined;
jest.mock('~/hooks/queries/queries', () => ({ useGetWorkbenchModelsQuery: () => ({ data: mockWorkbench, isError: mockWorkbenchFailed }) }));
jest.mock('~/hooks/queries/data-provider', () => ({
    useGetBsConfig: () => ({
        isError: mockListFailed,
        data: { models: [{ id: 3, displayName: 'Alpha' }, { id: 6, displayName: 'Beta' }, { id: 8, displayName: 'Delta', pricing_hint: { ratio: '1.00', base: true, free: false } }, { id: 10, displayName: 'Free one', pricing_hint: { ratio: null, base: false, free: true } }, { id: '', displayName: 'Blank' }] },
    }),
}));
const mockShowToast = jest.fn();
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockShowToast }) }));

const state = (patch: Partial<DefaultModelState>): DefaultModelState => ({
    personal: { mode: null, model_id: null, unavailable: false },
    tenant: { model_id: 6, visible: true },
    effective: { source: 'tenant', model_id: 6 },
    ...patch,
});

function show(initial: DefaultModelState) {
    jest.mocked(getDefaultModel).mockResolvedValue(initial);
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false } },
        logger: { log: () => undefined, warn: () => undefined, error: () => undefined },
    });
    render(<QueryClientProvider client={client}><DefaultModelSetting /></QueryClientProvider>);
}

async function pick(name: string) {
    const select = await screen.findByRole('combobox', { name: 'defaultModel.title' });
    fireEvent.keyDown(select, { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('option', { name }));
}

beforeEach(() => {
    mockListFailed = false;
    mockWorkbenchFailed = false;
    mockWorkbench = undefined;
    localStorage.clear();
    mockShowToast.mockReset();
    jest.mocked(saveDefaultModel).mockReset();
});

it('selects the company default when the employee follows the company', async () => {
    show(state({}));
    expect(await screen.findByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('BetadefaultModel.companySuffix');
});

it('shows "keep last" with the current model and the reason when nothing applies', async () => {
    localStorage.setItem('bs:u1:chatModel', '3');
    show(state({ tenant: { model_id: 6, visible: false }, effective: { source: 'last', model_id: null } }));
    expect(await screen.findByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('defaultModel.followLastCurrent:Alpha');
    expect(screen.getByText('defaultModel.reasonHidden')).toBeInTheDocument();
});

it('saves a pinned model and confirms', async () => {
    show(state({}));
    jest.mocked(saveDefaultModel).mockResolvedValue(state({
        personal: { mode: 'model', model_id: 3, unavailable: false }, effective: { source: 'personal', model_id: 3 },
    }));
    await pick('Alpha');
    await waitFor(() => expect(saveDefaultModel).toHaveBeenCalledWith({ mode: 'model', model_id: 3, version: 0 }));
    await waitFor(() => expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({ message: 'defaultModel.saved' })));
    expect(screen.getByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('Alpha');
});

it('picking the company default follows the company; "keep last" is stored', async () => {
    show(state({ personal: { mode: 'model', model_id: 3, unavailable: false }, effective: { source: 'personal', model_id: 3 } }));
    jest.mocked(saveDefaultModel).mockResolvedValue(state({}));
    await pick('BetadefaultModel.companySuffix');
    await waitFor(() => expect(saveDefaultModel).toHaveBeenCalledWith({ mode: null, version: 0 }));
    await pick('defaultModel.followLast');
    await waitFor(() => expect(saveDefaultModel).toHaveBeenLastCalledWith({ mode: 'last', version: 0 }));
});

it('restores the previous value when saving fails', async () => {
    show(state({}));
    jest.mocked(saveDefaultModel).mockRejectedValue(new Error('offline'));
    await pick('Alpha');
    await waitFor(() => expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({ message: 'defaultModel.saveFailed' })));
    expect(screen.getByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('BetadefaultModel.companySuffix');
});

it('retains the previous choice when both saving and the recovery read fail', async () => {
    show(state({}));
    expect(await screen.findByRole('combobox')).toHaveTextContent('Beta');
    jest.mocked(saveDefaultModel).mockRejectedValueOnce(new Error('save failed'));
    jest.mocked(getDefaultModel).mockRejectedValueOnce(new Error('read failed'));
    await pick('Alpha');
    await waitFor(() => expect(getDefaultModel).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByRole('combobox')).not.toBeDisabled());
    expect(screen.getByRole('combobox')).toHaveTextContent('Beta');
    expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({ message: 'defaultModel.saveFailed' }));
});

it('names the pinned model that is no longer available', async () => {
    show(state({ personal: { mode: 'model', model_id: 9, display_name: 'Gamma', unavailable: true } }));
    expect(await screen.findByRole('status')).toHaveTextContent('defaultModel.unavailable:Gamma,Beta');
    expect(screen.getByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('defaultModel.unavailableNamedOption:Gamma');
});

it('falls back to generic copy once the pinned model is deleted', async () => {
    show(state({ personal: { mode: 'model', model_id: 9, display_name: null, unavailable: true } }));
    expect(await screen.findByRole('status')).toHaveTextContent('defaultModel.unavailableUnnamed:,Beta');
    expect(screen.getByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('defaultModel.unavailableOption');
});

it('stays hidden when the server has no default-model support', async () => {
    jest.mocked(getDefaultModel).mockRejectedValue(new Error('404'));
    const client = new QueryClient({ logger: { log: () => undefined, warn: () => undefined, error: () => undefined } });
    const { container } = render(<QueryClientProvider client={client}><DefaultModelSetting /></QueryClientProvider>);
    await waitFor(() => expect(getDefaultModel).toHaveBeenCalled());
    await waitFor(() => expect(container).toBeEmptyDOMElement());
});

it('shows the credit ratio like the chat picker, without a base-model word', async () => {
    show(state({}));
    const select = await screen.findByRole('combobox', { name: 'defaultModel.title' });
    fireEvent.keyDown(select, { key: 'ArrowDown' });
    expect(await screen.findByRole('option', { name: 'Delta · 1.00x' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Free one · modelPicker.ratioFree' })).toBeInTheDocument();
});

it('spells out "Not set" when it is the chosen setting', async () => {
    show(state({ personal: { mode: 'last', model_id: null, unavailable: false }, effective: { source: 'last', model_id: null } }));
    expect(await screen.findByRole('combobox', { name: 'defaultModel.title' })).toHaveTextContent('defaultModel.followLastSelected');
});

it('describes the fallback of a withdrawn pick as the last-used model when no company default applies', async () => {
    show(state({ personal: { mode: 'model', model_id: 9, display_name: 'Gamma', unavailable: true }, tenant: { model_id: null, visible: false }, effective: { source: 'last', model_id: null } }));
    // No last pick here, so the chat falls back to the first model: name it.
    expect(await screen.findByRole('status')).toHaveTextContent('defaultModel.unavailable:Gamma,Alpha');
});

// Codex review P2-11, P2-12.
it('stores an explicit "Not set" when nothing was stored and the company has no usable default', async () => {
    show(state({ tenant: { model_id: null, visible: false }, effective: { source: 'last', model_id: null } }));
    jest.mocked(saveDefaultModel).mockResolvedValue(state({ personal: { mode: 'last', model_id: null, unavailable: false }, tenant: { model_id: null, visible: false }, effective: { source: 'last', model_id: null } }));
    const select = await screen.findByRole('combobox', { name: 'defaultModel.title' });
    fireEvent.keyDown(select, { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('option', { name: /defaultModel.followLastCurrent/ }));
    await waitFor(() => expect(saveDefaultModel).toHaveBeenCalledWith({ mode: 'last', version: 0 }));
});

it('locks the select while a save is in flight and re-reads the server after a failure', async () => {
    show(state({}));
    let fail: (error: Error) => void = () => undefined;
    jest.mocked(saveDefaultModel).mockImplementation(() => new Promise((_, reject) => { fail = reject; }));
    await pick('Alpha');
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'defaultModel.title' })).toHaveAttribute('aria-disabled', 'true'));
    const reads = jest.mocked(getDefaultModel).mock.calls.length;
    fail(new Error('offline'));
    await waitFor(() => expect(jest.mocked(getDefaultModel).mock.calls.length).toBeGreaterThan(reads));
    expect(saveDefaultModel).toHaveBeenCalledTimes(1);
});

// Codex review round 3 (P2-3, P2-7): the company-default item follows the company even when it is
// the model the employee pinned, and every save carries the version it was based on.
it('switches a pin that equals the company default to following the company', async () => {
    show(state({ personal: { mode: 'model', model_id: 6, unavailable: false, version: 5 }, effective: { source: 'personal', model_id: 6 } }));
    jest.mocked(saveDefaultModel).mockResolvedValue(state({}));
    await pick('BetadefaultModel.companySuffix');
    await waitFor(() => expect(saveDefaultModel).toHaveBeenCalledWith({ mode: null, version: 5 }));
});

// Codex review (P1): when the model list's refresh failed, the page offers (and names as the
// fallback) only models the workbench config still lists as visible, never withdrawn ones.
it('offers only models confirmed visible when the model list is stale', async () => {
    mockListFailed = true;
    mockWorkbench = { models: [{ id: 6 }, { id: 8 }] };
    show(state({ tenant: { model_id: 3, visible: false }, effective: { source: 'last', model_id: null } }));
    const select = await screen.findByRole('combobox', { name: 'defaultModel.title' });
    expect(select).toHaveTextContent('defaultModel.followLastCurrent:Beta');
    fireEvent.keyDown(select, { key: 'ArrowDown' });
    expect(await screen.findByRole('option', { name: /^Beta/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /^Alpha/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /^Free one/ })).not.toBeInTheDocument();
});

it('keeps the last workbench restrictions when both catalog requests fail', async () => {
    mockListFailed = mockWorkbenchFailed = true;
    mockWorkbench = { models: [{ id: 6 }] };
    show(state({}));
    fireEvent.keyDown(await screen.findByRole('combobox'), { key: 'ArrowDown' });
    expect(await screen.findByRole('option', { name: /^Beta/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /^Alpha/ })).not.toBeInTheDocument();
});

it('names the same fallback as a new chat when the new company model is absent from the cached list', async () => {
    mockListFailed = true;
    mockWorkbench = { models: [{ id: 6 }, { id: 8 }, { id: 11 }] };
    localStorage.setItem('bs:u1:chatModel', '8');
    show(state({
        personal: { mode: 'model', model_id: 3, display_name: 'Alpha', unavailable: true },
        tenant: { model_id: 11, display_name: 'New', visible: true },
        effective: { source: 'tenant', model_id: 11 },
    }));
    expect(await screen.findByRole('status')).toHaveTextContent('defaultModel.unavailable:Alpha,Delta');
});

it('shows the actual fallback instead of a raw company id missing from the list', async () => {
    localStorage.setItem('bs:u1:chatModel', '8');
    show(state({ tenant: { model_id: 11, visible: true }, effective: { source: 'tenant', model_id: 11 } }));
    expect(await screen.findByRole('combobox')).toHaveTextContent('defaultModel.followLastCurrent:Delta');
    expect(screen.getByText('defaultModel.reasonMissing')).toBeInTheDocument();
});

it('explains the actual fallback when only the refreshed catalog is missing the pin', async () => {
    mockListFailed = true;
    mockWorkbench = { models: [{ id: 6 }, { id: 8 }] };
    localStorage.setItem('bs:u1:chatModel', '8');
    show(state({
        personal: { mode: 'model', model_id: 3, display_name: 'Alpha', unavailable: false },
        effective: { source: 'personal', model_id: 3 },
    }));
    expect(await screen.findByRole('combobox')).toHaveTextContent('defaultModel.unavailableNamedOption:Alpha');
    expect(screen.getByRole('status')).toHaveTextContent('defaultModel.unavailable:Alpha,Delta');
});

it('keeps the unavailable pin visible without promising a fallback when no models are usable', async () => {
    mockListFailed = true;
    mockWorkbench = { models: [{ id: 3 }] };
    show(state({
        personal: { mode: 'model', model_id: 3, display_name: 'Alpha', unavailable: true },
        tenant: { model_id: null, visible: false }, effective: { source: 'last', model_id: null },
    }));
    expect(await screen.findByRole('combobox')).toHaveTextContent('defaultModel.unavailableNamedOption:Alpha');
    expect(screen.getByRole('status')).toHaveTextContent('defaultModel.noAvailableModels');
});
