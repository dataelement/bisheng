import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ChatMessage } from '@bisheng/chat/core';
import { getAssistantRuntimeFile, getAssistantRuntimeFileContent } from '~/api/assistantRuntime';
import { ClientMessageAttachments } from './ClientMessageAttachments';

jest.mock('~/api/assistantRuntime', () => ({ getAssistantRuntimeFile: jest.fn(), getAssistantRuntimeFileContent: jest.fn() }));
jest.mock('@bisheng/chat', () => ({ ...jest.requireActual('../../../../../packages/chat/src/components/ConversationAttachments'),
    useAttachmentObjectUrls: jest.requireActual('../../../../../packages/chat/src/hooks/useAttachmentObjectUrls').useAttachmentObjectUrls }));
jest.mock('~/api/chatApi', () => ({ getAttachmentUrl: jest.fn() }));
jest.mock('~/api/request', () => ({ showApiError: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/utils', () => ({ downloadFile: jest.fn(), cn: (...values: string[]) => values.join(' ') }));
jest.mock('~/components/Chat/attachments/MediaAttachmentChip', () => ({ MediaAttachmentChip: () => null }));
jest.mock('~/pages/knowledge/FilePreview', () => ({ __esModule: true,
    default: ({ fileUrl, compactMode, onDownloadFile, onClose }: {
        fileUrl: string; compactMode?: boolean; onDownloadFile?: () => void; onClose?: () => void;
    }) => <div data-testid="reader" data-compact={Boolean(compactMode)}>
        {fileUrl}<button onClick={onDownloadFile}>Download file</button>
        {onClose && <button onClick={onClose}>Close preview</button>}
    </div> }));

const file = { id: 'stable', name: 'report.xlsx', url: '/api/v1/assistant/runtime/files/stable', contentHash: 'old', raw: { file_id: 'stable', file_url: '/api/v1/assistant/runtime/files/stable' } };
const message: ChatMessage = { key: 'answer', kind: 'answer', category: 'answer', text: '', reasoning: '', payload: null, files: [file], final: true, raw: {}, issues: [] };

beforeEach(() => {
    jest.clearAllMocks();
    URL.createObjectURL = jest.fn().mockReturnValue('blob:authorized');
    URL.revokeObjectURL = jest.fn();
    (getAssistantRuntimeFileContent as jest.Mock).mockResolvedValue(new Blob(['file bytes']));
});
it('loads current metadata again before preview and keeps a real file with a format warning', async () => {
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValueOnce({ file_id: 'stable', file_name: 'report.xlsx', file_url: file.url, content_hash: 'second', warning: 'format warning' })
        .mockResolvedValueOnce({ file_id: 'stable', file_name: 'report.xlsx', file_url: file.url, content_hash: 'third', warning: 'current warning' });
    render(<ClientMessageAttachments message={message} conversationId="chat" />);
    await screen.findByText('format warning');
    fireEvent.click(screen.getByText('report.xlsx'));
    await waitFor(() => expect(screen.getByTestId('reader')).toHaveTextContent('blob:authorized'));
    expect(getAssistantRuntimeFileContent).toHaveBeenCalledWith('stable', expect.any(AbortSignal));
    expect(screen.getAllByText('current warning').length).toBeGreaterThan(0);
    expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(2);
});
it('leaves anonymous delivery cards unavailable without turning the upload receipt into a download', async () => {
    render(<ClientMessageAttachments message={message} conversationId="public" isGuestMode />);
    await screen.findByText('shared:app_chat.attachment_unavailable');
    expect(getAssistantRuntimeFile).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /report.xlsx/ })).toBeDisabled();
});

it('does not open a reader when the authorized byte request is rejected', async () => {
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValue({ file_id: 'stable', file_name: 'report.xlsx', file_url: file.url });
    (getAssistantRuntimeFileContent as jest.Mock).mockRejectedValue(new Error('unavailable'));
    render(<ClientMessageAttachments message={message} conversationId="chat" />);
    fireEvent.click(screen.getByText('report.xlsx'));
    await waitFor(() => expect(getAssistantRuntimeFileContent).toHaveBeenCalled());
    expect(screen.queryByTestId('reader')).toBeNull();
    expect(URL.createObjectURL).not.toHaveBeenCalled();
});

it('shows full knowledge preview controls and downloads through the authorized file service', async () => {
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValue({ file_id: 'stable', file_name: file.name, file_url: file.url, content_hash: 'current' });
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    render(<ClientMessageAttachments message={message} conversationId="workflow-chat" />);
    fireEvent.click(screen.getByText(file.name));
    const reader = await screen.findByTestId('reader');
    expect(reader).toHaveAttribute('data-compact', 'false');
    expect(screen.queryByRole('textbox')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Download file' }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(3);
    expect(click.mock.instances[0]).toMatchObject({ href: 'blob:authorized', download: file.name });
    expect(screen.getByRole('dialog', { name: file.name })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Close preview' }));
    await waitFor(() => expect(screen.queryByTestId('reader')).toBeNull());
    click.mockRestore();
});

it('offers PPTX download without passing the original to the PDF reader', async () => {
    const presentation = { ...file, name: 'slides.PPTX' };
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValue({
        file_id: 'stable', file_name: presentation.name, file_url: file.url, content_hash: 'current',
    });
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    render(<ClientMessageAttachments message={{ ...message, files: [presentation] }} conversationId="workflow-chat" />);
    fireEvent.click(screen.getByText(presentation.name));
    expect(await screen.findByText('shared:knowledge.preview.unsupported')).toBeInTheDocument();
    expect(screen.queryByTestId('reader')).toBeNull();
    expect(getAssistantRuntimeFileContent).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.attachment_download_original' }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(getAssistantRuntimeFileContent).toHaveBeenCalledWith('stable', expect.any(AbortSignal));
    expect(click.mock.instances[0]).toMatchObject({ href: 'blob:authorized', download: presentation.name });
    click.mockRestore();
});

it.each(['doc', 'ppt', 'PPTX', 'wps', 'dps', 'et'])('downloads a user-uploaded %s directly', async extension => {
    const upload = { ...file, name: `upload.${extension}` };
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValue({ file_id: upload.id, file_name: upload.name, file_url: upload.url });
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    render(<ClientMessageAttachments message={{ ...message, kind: 'user', files: [upload] }} conversationId="assistant" userUpload />);
    fireEvent.click(screen.getByRole('button', { name: /attachment_download_original/ }));
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    expect(click.mock.instances[0]).toMatchObject({ href: 'blob:authorized', download: upload.name });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(getAssistantRuntimeFileContent).toHaveBeenCalledWith(upload.id, expect.any(AbortSignal));
    click.mockRestore();
});

it('opens the preview for a supported user upload', async () => {
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValue({ file_id: file.id, file_name: file.name, file_url: file.url });
    render(<ClientMessageAttachments message={{ ...message, kind: 'user' }} conversationId="assistant" userUpload />);
    fireEvent.click(screen.getByRole('button', { name: /file_preview/ }));
    expect(await screen.findByTestId('reader')).toHaveTextContent('blob:authorized');
});
