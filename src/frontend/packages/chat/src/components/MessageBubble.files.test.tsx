import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { normalizeHistory } from '../core/normalizeHistory';
import { MessageBubble } from './MessageBubble';

it('keeps published file identity, content hash and warnings in historical messages', () => {
    const [message] = normalizeHistory([{ category: 'answer', files: [{ file_id: 'stable', file_name: 'report.xlsx', file_url: '/files/stable', content_hash: 'new', warning: 'format warning' }] }], { mode: 'assistant', sessionKey: 'chat' });
    expect(message.files[0]).toMatchObject({ id: 'stable', contentHash: 'new', warning: 'format warning' });
});
it('places user attachments above the text and leaves answer attachments after it', () => {
    const view = render(<MessageBubble attachmentsFirst attachments={<span>original.docx</span>}><p>Question</p></MessageBubble>);
    expect(screen.getByText('original.docx').compareDocumentPosition(screen.getByText('Question')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    view.rerender(<MessageBubble attachments={<span>deliverable.docx</span>}><p>Answer</p></MessageBubble>);
    expect(screen.getByText('Answer').compareDocumentPosition(screen.getByText('deliverable.docx')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
