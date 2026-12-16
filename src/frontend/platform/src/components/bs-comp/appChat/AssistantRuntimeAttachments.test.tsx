import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { getAssistantRuntimeFile, getAssistantRuntimeFileContent } from '@/controllers/API/assistantRuntime';
import { AssistantRuntimeAttachments } from './AssistantRuntimeAttachments';

vi.mock('@/controllers/API/assistantRuntime', () => ({ getAssistantRuntimeFile: vi.fn(), getAssistantRuntimeFileContent: vi.fn() }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
vi.mock('@/components/bs-comp/preview/DocumentPreview', () => ({ PlatformTextPreview: ({ filePath }: { filePath: string }) => <div data-testid="reader">{filePath}</div>, PlatformDocxPreview: () => null, PlatformImagePreview: () => null }));
const file = { id: 'file-1', name: 'report.txt', url: '/api/v1/assistant/runtime/files/file-1', raw: { file_url: '/api/v1/assistant/runtime/files/file-1' } };
beforeEach(() => {
    vi.clearAllMocks();
    URL.createObjectURL = vi.fn().mockReturnValue('blob:authorized');
    URL.revokeObjectURL = vi.fn();
    vi.mocked(getAssistantRuntimeFile).mockResolvedValue({ file_id: 'file-1', file_name: 'report.txt', file_url: file.url, content_hash: 'current' });
    vi.mocked(getAssistantRuntimeFileContent).mockResolvedValue(new Blob(['report']));
});
it('opens a preview from authorized bytes and releases the object URL on unmount', async () => {
    const view = render(<AssistantRuntimeAttachments files={[file]} />);
    fireEvent.click(screen.getByText('report.txt'));
    await waitFor(() => expect(screen.getByTestId('reader')).toHaveTextContent('blob:authorized'));
    expect(getAssistantRuntimeFileContent).toHaveBeenCalledWith('file-1', expect.any(AbortSignal));
    expect(screen.getByText('shared:app_chat.file_preview')).toBeInTheDocument();
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:authorized');
});
it('keeps rejected bytes out of the preview', async () => {
    vi.mocked(getAssistantRuntimeFileContent).mockRejectedValue(new Error('unavailable'));
    render(<AssistantRuntimeAttachments files={[file]} />);
    fireEvent.click(screen.getByText('report.txt'));
    await waitFor(() => expect(getAssistantRuntimeFileContent).toHaveBeenCalled());
    expect(screen.queryByTestId('reader')).toBeNull();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
});

it('permits clicking again after a transient metadata failure', async () => {
    vi.mocked(getAssistantRuntimeFile).mockRejectedValueOnce(new Error('temporary network failure'));
    render(<AssistantRuntimeAttachments files={[file]} />);
    await waitFor(() => expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByText('report.txt'));
    await waitFor(() => expect(screen.getByTestId('reader')).toHaveTextContent('blob:authorized'));
    expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(2);
});
