import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getAssistantRuntimeFile, getAssistantRuntimeFileContent } from '@/controllers/API/assistantRuntime';
import { AssistantRuntimeAttachments } from './AssistantRuntimeAttachments';

vi.mock('@/controllers/API/assistantRuntime', () => ({ getAssistantRuntimeFile: vi.fn(), getAssistantRuntimeFileContent: vi.fn() }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
const objectUrl = 'blob:http://192.168.106.116:3001/authorized-file';
// eslint-disable-next-line no-restricted-syntax -- User-supplied file bytes for the regression fixture.
const content = '交接编号=莲七';
// eslint-disable-next-line no-restricted-syntax -- User-supplied file name for the regression fixture.
const file = { id: 'file-1', name: '交接.txt', url: '/api/v1/assistant/runtime/files/file-1', raw: { file_url: '/api/v1/assistant/runtime/files/file-1' } };
beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
        if (url !== objectUrl) throw new Error('Invalid preview URL');
        return new Response(content);
    }));
    URL.createObjectURL = vi.fn().mockReturnValue(objectUrl);
    URL.revokeObjectURL = vi.fn();
    vi.mocked(getAssistantRuntimeFile).mockResolvedValue({ file_id: 'file-1', file_name: file.name, file_url: file.url, content_hash: 'current' });
    vi.mocked(getAssistantRuntimeFileContent).mockResolvedValue(new Blob([content], { type: 'text/plain' }));
});
afterEach(() => vi.unstubAllGlobals());
it('opens a preview from authorized bytes and releases the object URL on unmount', async () => {
    const view = render(<AssistantRuntimeAttachments files={[file]} />);
    fireEvent.click(screen.getByText(file.name));
    expect(await screen.findByText(content)).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(objectUrl, { signal: expect.any(AbortSignal) });
    expect(getAssistantRuntimeFileContent).toHaveBeenCalledWith('file-1', expect.any(AbortSignal));
    expect(screen.getByText('shared:app_chat.file_preview')).toBeInTheDocument();
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith(objectUrl);
});
it('keeps rejected bytes out of the preview', async () => {
    vi.mocked(getAssistantRuntimeFileContent).mockRejectedValue(new Error('unavailable'));
    render(<AssistantRuntimeAttachments files={[file]} />);
    fireEvent.click(screen.getByText(file.name));
    await waitFor(() => expect(getAssistantRuntimeFileContent).toHaveBeenCalled());
    expect(screen.queryByText(content)).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
});

it('permits clicking again after a transient metadata failure', async () => {
    vi.mocked(getAssistantRuntimeFile).mockRejectedValueOnce(new Error('temporary network failure'));
    render(<AssistantRuntimeAttachments files={[file]} />);
    await waitFor(() => expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByText(file.name));
    expect(await screen.findByText(content)).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(objectUrl, { signal: expect.any(AbortSignal) });
    expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(2);
});

it('uses the knowledge toolbar to zoom, reauthorize downloads and close without AI chat', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    const view = render(<AssistantRuntimeAttachments files={[file]} />);
    fireEvent.click(screen.getByText(file.name));
    const text = await screen.findByText(content);
    expect(screen.getByRole('dialog', { name: file.name })).toBeInTheDocument();
    expect(view.baseElement.querySelector('[data-slot="file-preview-toolbar"]')).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'app_chat.zoom_in' }));
    expect(text.parentElement).toHaveStyle({ transform: 'scale(1.25)' });
    fireEvent.click(screen.getByRole('button', { name: 'app_chat.download' }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(3);
    expect(click.mock.instances[0]).toMatchObject({ href: objectUrl, download: file.name });
    const close = screen.getByRole('button', { name: 'app_chat.close' });
    expect(close.closest('[data-slot="file-preview-toolbar"]')).toBe(
        screen.getByRole('button', { name: 'app_chat.download' }).closest('[data-slot="file-preview-toolbar"]'),
    );
    fireEvent.click(close);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    click.mockRestore();
});

it('localizes the PPTX preview state and requests content only on download', async () => {
    const presentation = { ...file, name: 'slides.pptx' };
    vi.mocked(getAssistantRuntimeFile).mockResolvedValue({
        file_id: 'file-1', file_name: presentation.name, file_url: file.url, content_hash: 'current',
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    render(<AssistantRuntimeAttachments files={[presentation]} />);
    fireEvent.click(screen.getByText(presentation.name));
    expect(await screen.findByText('shared:knowledge.preview.unsupported')).toBeInTheDocument();
    expect(getAssistantRuntimeFileContent).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.attachment_download_original' }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(getAssistantRuntimeFileContent).toHaveBeenCalledWith('file-1', expect.any(AbortSignal));
    expect(click.mock.instances[0]).toMatchObject({ href: objectUrl, download: presentation.name });
    click.mockRestore();
});

it('downloads an uploaded presentation on the primary click without opening a dialog', async () => {
    const presentation = { ...file, name: 'upload.pptx' };
    vi.mocked(getAssistantRuntimeFile).mockResolvedValue({
        file_id: presentation.id, file_name: presentation.name, file_url: presentation.url,
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    render(<AssistantRuntimeAttachments files={[presentation]} userUpload />);
    fireEvent.click(screen.getByRole('button', { name: /attachment_download_original/ }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(click.mock.instances[0]).toMatchObject({ href: objectUrl, download: presentation.name });
    expect(screen.queryByRole('dialog')).toBeNull();
    click.mockRestore();
});

it('opens supported uploads in the preview', async () => {
    render(<AssistantRuntimeAttachments files={[file]} userUpload />);
    fireEvent.click(screen.getByRole('button', { name: /file_preview/ }));
    expect(await screen.findByText(content)).toBeInTheDocument();
});
