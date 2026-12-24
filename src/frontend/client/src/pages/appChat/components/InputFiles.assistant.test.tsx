import { normalizeApiError } from '@bisheng/api-client';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import InputFiles from './InputFiles';

jest.mock('~/api/apps', () => ({ uploadChatFile: jest.fn() }));
jest.mock('~/api/linsight', () => ({ checkFileParseStatus: jest.fn() }));
jest.mock('~/hooks/useLocalize', () => ({ __esModule: true, default: () => (key: string) => key }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: jest.fn() }) }));
jest.mock('~/components/svg', () => ({ AttachmentIcon: () => null }));
jest.mock('@bisheng/ui', () => ({
    Button: ({ onClick, children }: { onClick: () => void; children: string }) =>
        <button type="button" onClick={onClick}>{children}</button>,
}));
jest.mock('~/components/Chat/attachments/UploadAttachmentThumbnail', () => ({
    FileUploadThumbnail: ({ fileName, onRemove }: { fileName: string; onRemove: () => void }) =>
        <button type="button" onClick={onRemove}>{fileName}</button>,
}));

it('queues across selections, skips a removed file, and retries a failed file independently', async () => {
    const path = (name: string) => ({ filepath: `/files/${name}` });
    let finishFirst: (result: ReturnType<typeof path>) => void;
    const firstUpload = new Promise<ReturnType<typeof path>>(resolve => { finishFirst = resolve; });
    const upload = jest.fn().mockReturnValueOnce(firstUpload)
        .mockRejectedValueOnce(normalizeApiError({ status_code: 10428 }, { message: 'Workspace busy' }))
        .mockResolvedValueOnce(path('last.pdf'));
    const onChange = jest.fn();
    const input = createRef<{ upload: (files: File[]) => void }>();
    const props = {
        ref: input, v: 'v1', showVoice: false, accepts: '.txt,.png,.pdf', size: 5,
        onChange, uploadFile: upload, hideTrigger: true,
    };
    render(<InputFiles {...props} />);
    const first = new File(['text'], 'first.txt');
    const removed = new File(['image'], 'removed.png');
    const last = new File(['pdf'], 'last.pdf');
    act(() => {
        input.current?.upload([first, removed]);
        input.current?.upload([last]);
    });
    await waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload.mock.calls[0][0]).toBe(first);
    fireEvent.click(screen.getByRole('button', { name: 'removed.png' }));
    expect(onChange.mock.calls.every(([value]) => value === null)).toBe(true);
    await act(async () => finishFirst(path('first.txt')));

    await screen.findByText('Workspace busy');
    expect(upload.mock.calls.map(([file]) => file)).toEqual([first, last]);
    expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ name: 'first.txt' })]);
    fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith([
        expect.objectContaining({ name: 'first.txt' }),
        expect.objectContaining({ name: 'last.pdf' }),
    ]));
    expect(upload.mock.calls.map(([file]) => file)).toEqual([first, last, last]);
});
