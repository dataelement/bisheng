import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ChatMessage } from '@bisheng/chat/core';
import { getAssistantRuntimeFile } from '~/api/assistantRuntime';
import { ClientMessageAttachments } from './ClientMessageAttachments';

jest.mock('~/api/assistantRuntime', () => ({ getAssistantRuntimeFile: jest.fn() }));
jest.mock('@bisheng/chat', () => ({ ConversationAttachments: jest.requireActual('../../../../../packages/chat/src/components/ConversationAttachments').ConversationAttachments }));
jest.mock('~/api/chatApi', () => ({ getAttachmentUrl: jest.fn() }));
jest.mock('~/api/request', () => ({ showApiError: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/utils', () => ({ downloadFile: jest.fn(), cn: (...values: string[]) => values.join(' ') }));
jest.mock('~/components/Chat/attachments/MediaAttachmentChip', () => ({ MediaAttachmentChip: () => null }));
jest.mock('~/pages/knowledge/FilePreview', () => ({ __esModule: true, default: ({ fileUrl }: { fileUrl: string }) => <div data-testid="reader">{fileUrl}</div> }));

const file = { id: 'stable', name: 'report.xlsx', url: '/api/v1/assistant/runtime/files/stable', contentHash: 'old', raw: { file_id: 'stable', file_url: '/api/v1/assistant/runtime/files/stable' } };
const message: ChatMessage = { key: 'answer', kind: 'answer', category: 'answer', text: '', reasoning: '', payload: null, files: [file], final: true, raw: {}, issues: [] };

beforeEach(() => jest.clearAllMocks());
it('loads current metadata again before preview and keeps a real file with a format warning', async () => {
    (getAssistantRuntimeFile as jest.Mock).mockResolvedValueOnce({ file_id: 'stable', file_name: 'report.xlsx', file_url: file.url, content_hash: 'second', warning: 'format warning' })
        .mockResolvedValueOnce({ file_id: 'stable', file_name: 'report.xlsx', file_url: file.url, content_hash: 'third', warning: 'current warning' });
    render(<ClientMessageAttachments message={message} conversationId="chat" />);
    await screen.findByText('format warning');
    fireEvent.click(screen.getByText('report.xlsx'));
    await waitFor(() => expect(screen.getByTestId('reader')).toHaveTextContent('content_hash=third'));
    expect(screen.getAllByText('current warning').length).toBeGreaterThan(0);
    expect(getAssistantRuntimeFile).toHaveBeenCalledTimes(2);
});
it('leaves anonymous delivery cards unavailable without turning the upload receipt into a download', async () => {
    render(<ClientMessageAttachments message={message} conversationId="public" isGuestMode />);
    await screen.findByText('shared:app_chat.attachment_unavailable');
    expect(getAssistantRuntimeFile).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /report.xlsx/ })).toBeDisabled();
});
