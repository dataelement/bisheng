import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { createRef } from 'react';
import McpServerEditorDialog from './EditMcp';
import { isMcpServiceUrl, McpOAuthEditor } from './McpOAuthEditor';

const mocks = vi.hoisted(() => ({
    get: vi.fn(), list: vi.fn(), save: vi.fn(), publish: vi.fn(), confirm: vi.fn(),
    parse: vi.fn(), update: vi.fn(), preview: vi.fn(),
}));
vi.mock('@/controllers/API/mcp', () => ({
    listMcpDrafts: mocks.list, getMcpDraft: mocks.get, saveMcpDraft: mocks.save,
    publishMcp: mocks.publish, previewMcp: mocks.preview, discoverMcp: vi.fn(),
}));
vi.mock('@/controllers/API/tools', () => ({
    getMcpServeByConfig: mocks.parse, updateTool: mocks.update, createTool: vi.fn(),
    deleteTool: vi.fn(), testMcpApi: vi.fn(),
}));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn(), handleUiRequest: (fn: unknown) => fn }));
vi.mock('@/util/utils', () => ({ isValidJSON: (text: string) => { try { JSON.parse(text); return true; } catch { return false; } } }));
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({ bsConfirm: mocks.confirm }));

const draft = {
    id: 'draft', name: 'Desk', url: 'https://desk.test/mcp', redirect_uri: 'https://return.test/callback',
    status: 'draft', stage: 'draft', client_id: '', purpose: '', supported_scopes: [], scopes: [],
    tools: [], account: '', affected_apps: ['Assistant'], revision: 17,
};
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('AC-03 accepts only HTTPS service addresses without user information, queries or fragments', () => {
    expect(isMcpServiceUrl(draft.url)).toBe(true);
    for (const url of ['http://desk.test', 'https://user@desk.test', draft.url + '?token=bad', draft.url + '#key']) {
        expect(isMcpServiceUrl(url)).toBe(false);
    }
});

it('AC-01/03 switches from service identity to a separate draft without any fixed credentials', async () => {
    mocks.list.mockResolvedValue([]);
    mocks.save.mockResolvedValue(draft);
    const ref = createRef<{ open: (...args: unknown[]) => void }>();
    render(<McpServerEditorDialog ref={ref} onReload={vi.fn()} />);
    act(() => ref.current?.open({ id: 3, name: 'Desk', openapi_schema: '{"mcpServers":{"main":{"url":"https://desk.test","token":"private"}}}' }));
    fireEvent.click(screen.getByText('mcpEditor.personal'));
    await waitFor(() => expect(screen.getByPlaceholderText('https://example.com/mcp')).not.toBeDisabled());
    expect(screen.queryByPlaceholderText('tools.enterOpenAPISchema')).toBeNull();
    fireEvent.change(screen.getByPlaceholderText('https://example.com/mcp'), { target: { value: draft.url } });
    fireEvent.click(screen.getByText('mcpEditor.save'));
    expect(await screen.findByDisplayValue(draft.redirect_uri)).toHaveAttribute('readonly');
    expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ name: 'Desk', tool_type_id: 3, url: draft.url }));
    expect(JSON.stringify(mocks.save.mock.calls)).not.toContain('private');
    expect(mocks.parse).not.toHaveBeenCalled();
    expect(mocks.publish).not.toHaveBeenCalled();
});

it('AC-06/07 only publishes manually selected tools after explicit confirmation', async () => {
    mocks.list.mockResolvedValue([]);
    mocks.get.mockResolvedValue({ ...draft, status: 'verified', stage: 'catalog', account: 'a***',
        tools: [{ name: 'read', inputSchema: {} }, { name: 'close', inputSchema: { ticket: 'string' } }] });
    const onPublished = vi.fn();
    render(<McpOAuthEditor versionId="draft" name="" onPublished={onPublished} />);
    expect(await screen.findByText('mcpEditor.enable')).toBeDisabled();
    expect(screen.getByText(/ticket/)).toBeInTheDocument();
    fireEvent.click(screen.getByText('read'));
    fireEvent.click(screen.getByText('mcpEditor.enable'));
    expect(mocks.publish).not.toHaveBeenCalled();
    await act(async () => mocks.confirm.mock.calls[0][0].onOk(vi.fn()));
    expect(mocks.publish).toHaveBeenCalledWith('draft', ['read'], 17);
    expect(onPublished).toHaveBeenCalledOnce();
});

it('AC-08 requires fresh service JSON and confirms the impact before switching away from user OAuth', async () => {
    mocks.list.mockResolvedValue([]);
    mocks.get.mockResolvedValue({ ...draft, status: 'published' });
    mocks.parse.mockResolvedValue({ children: [], server_host: 'https://new.test' });
    mocks.update.mockResolvedValue({ id: 3 });
    const ref = createRef<{ open: (...args: unknown[]) => void }>();
    render(<McpServerEditorDialog ref={ref} onReload={vi.fn()} />);
    act(() => ref.current?.open({ id: 3, name: 'Desk', openapi_schema: '{"auth_mode":"user_oauth","version_id":"draft"}' }));
    await screen.findByText('mcpEditor.published');
    fireEvent.click(screen.getByText('mcpEditor.service'));
    const config = screen.getByPlaceholderText('tools.enterOpenAPISchema');
    expect(config).toHaveValue('');
    fireEvent.change(config, { target: { value: '{"mcpServers":{"main":{"url":"https://new.test"}}}' } });
    fireEvent.click(screen.getByText('save'));
    await waitFor(() => expect(mocks.confirm).toHaveBeenCalled());
    expect(mocks.update).not.toHaveBeenCalled();
    await act(async () => mocks.confirm.mock.calls[0][0].onOk(vi.fn()));
    expect(mocks.update).toHaveBeenCalledWith(expect.objectContaining({ id: 3, confirm_auth_change: true, expected_oauth_version: 'draft' }));
});

it('AC-04/06 saves only selected scopes, forgets the secret, and never publishes on a successful callback', async () => {
    const editable = {
        ...draft, status: 'discovered', stage: 'discover', supported_scopes: ['read', 'write'],
        client_id: 'registration', issuer: 'https://issuer.test', purpose: 'Tickets',
    };
    const saved = { ...editable, has_secret: true, scopes: ['read'] };
    const verified = {
        ...saved, status: 'verified', stage: 'catalog', enterprise: 'ACME', account: 'w***',
        tools: [{ name: 'inbox', inputSchema: { count: 'number' } }],
    };
    mocks.list.mockResolvedValue([]);
    mocks.get.mockResolvedValueOnce(editable).mockResolvedValue(verified);
    mocks.save.mockResolvedValue(saved);
    mocks.preview.mockResolvedValue({ authorization_url: 'https://issuer.test/authorize' });
    const tab = { location: { replace: vi.fn() }, close: vi.fn() };
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    try {
        render(<McpOAuthEditor versionId="draft" name="" onPublished={vi.fn()} />);
        fireEvent.click(await screen.findByText('read'));
        const secret = document.querySelector<HTMLInputElement>('input[type=password]')!;
        fireEvent.change(secret, { target: { value: 'fresh' } });
        fireEvent.click(screen.getByText('mcpEditor.preview'));
        await waitFor(() => expect(tab.location.replace).toHaveBeenCalledWith('https://issuer.test/authorize'));
        expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ client_secret: 'fresh', scopes: ['read'] }));
        expect(secret).toHaveValue('');
        expect(mocks.preview).toHaveBeenCalledWith('draft');
        fireEvent.click(screen.getByText('shared:mcpPending.refresh'));
        expect(await screen.findByText('ACME · w***')).toBeInTheDocument();
        expect(screen.getByText('inbox')).toBeInTheDocument();
        expect(screen.getByText('mcpEditor.enable')).toBeDisabled();
        expect(mocks.publish).not.toHaveBeenCalled();
        expect(mocks.update).not.toHaveBeenCalled();
    } finally {
        open.mockRestore();
    }
});
