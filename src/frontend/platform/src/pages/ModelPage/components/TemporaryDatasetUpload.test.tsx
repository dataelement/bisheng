import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { TemporaryDatasetUpload } from './TemporaryDatasetUpload';
import { type TrainingFile, uploadTrainingFile } from '@/controllers/API/finetuneV2';

vi.mock('@/controllers/API/finetuneV2', () => ({ uploadTrainingFile: vi.fn() }));
const result: TrainingFile = { id: 'temporary-file', upload_id: 'temporary-file', temporary: true, url: 'temporary/train.json', name: 'train.json', num: 2,
    dataset_report: { data_type: 'text', samples: 2, media: 0, sha256: 'checked-hash', validated: true } };
const props = { onClose: vi.fn(), onImported: vi.fn(), onBusyChange: vi.fn() };
const uploadButton = () => screen.getByRole('button', { name: 'finetune.datasetImportAndCheck' });
const input = () => screen.getByLabelText('finetune.uploadDataset') as HTMLInputElement;
async function drop(files: File[]) {
    await act(async () => {
        fireEvent.drop(screen.getByRole('button', { name: 'finetune.localUploadDropHint' }), { dataTransfer: {
            files, items: files.map(file => ({ kind: 'file', type: file.type, getAsFile: () => file })), types: ['Files'],
        } });
    });
}
beforeEach(() => { vi.resetAllMocks(); vi.mocked(uploadTrainingFile).mockResolvedValue(result); });
afterEach(cleanup);

it('opens the native picker by click or keyboard and shows, replaces, cancels and removes a selection', async () => {
    render(<TemporaryDatasetUpload dataType="text" {...props} />);
    const user = userEvent.setup();
    const click = vi.spyOn(input(), 'click');
    await user.click(screen.getByRole('button', { name: 'finetune.localUploadDropHint' }));
    expect(click).toHaveBeenCalledOnce();
    screen.getByRole('button', { name: 'finetune.localUploadDropHint' }).focus();
    await user.keyboard('{Enter}');
    expect(click).toHaveBeenCalledTimes(2);
    await act(async () => { fireEvent.change(input(), { target: { files: [new File(['data'], 'train.json', { type: 'application/json' })] } }); });
    expect(await screen.findByText('train.json')).toBeInTheDocument();
    expect(screen.getByText('4 B')).toBeInTheDocument();
    expect(uploadButton()).toBeEnabled();
    expect(uploadTrainingFile).not.toHaveBeenCalled();
    const beforeReplace = click.mock.calls.length;
    await user.click(screen.getByRole('button', { name: 'finetune.localUploadReplace' }));
    expect(click).toHaveBeenCalledTimes(beforeReplace + 1);
    await act(async () => { fireEvent.change(input(), { target: { files: [] } }); });
    expect(screen.getByText('train.json')).toBeInTheDocument();
    await act(async () => { fireEvent.change(input(), { target: { files: [new File(['next'], 'replacement.jsonl', { type: 'text/plain' })] } }); });
    expect(await screen.findByText('replacement.jsonl')).toBeInTheDocument();
    expect(screen.queryByText('train.json')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'finetune.localUploadRemove' }));
    expect(screen.queryByText('replacement.jsonl')).not.toBeInTheDocument();
    expect(uploadButton()).toBeDisabled();
});

it('accepts a single dragged package and only imports after explicit confirmation', async () => {
    vi.mocked(uploadTrainingFile).mockResolvedValue({ ...result, dataset_report: { ...result.dataset_report, data_type: 'image_text' } });
    render(<TemporaryDatasetUpload dataType="image_text" {...props} />);
    const file = new File(['zip'], 'images.zip', { type: 'application/zip' });
    await drop([file]);
    expect(await screen.findByText('images.zip')).toBeInTheDocument();
    expect(screen.getByText('finetune.localUploadPackageFormats')).toBeInTheDocument();
    expect(uploadTrainingFile).not.toHaveBeenCalled();
    fireEvent.click(uploadButton());
    await waitFor(() => expect(props.onImported).toHaveBeenCalledOnce());
    expect(uploadTrainingFile).toHaveBeenCalledWith(file, expect.any(Function));
    expect(props.onClose).toHaveBeenCalledOnce();
    expect(props.onBusyChange.mock.calls).toEqual([[true], [false]]);
});

it('rejects unsupported types and multiple files and clears the previous pending selection', async () => {
    const view = render(<TemporaryDatasetUpload dataType="text" {...props} />);
    await drop([new File(['valid'], 'valid.zip', { type: 'application/zip' })]);
    expect(await screen.findByText('valid.zip')).toBeInTheDocument();
    await drop([new File(['wrong'], 'rows.csv', { type: 'application/json' })]);
    expect(await screen.findByRole('alert')).toHaveTextContent('finetune.localUploadFormatError');
    expect(screen.queryByText('valid.zip')).not.toBeInTheDocument();
    expect(uploadButton()).toBeDisabled();
    await drop([new File(['one'], 'one.zip'), new File(['two'], 'two.zip')]);
    expect(screen.getByRole('alert')).toHaveTextContent('finetune.localUploadSingleFile');
    view.rerender(<TemporaryDatasetUpload dataType="video_text" {...props} />);
    await drop([new File(['json'], 'train.json', { type: 'application/json' })]);
    expect(screen.getByRole('alert')).toHaveTextContent('finetune.localUploadFormatError');
    expect(uploadTrainingFile).not.toHaveBeenCalled();
});

it('clears the previous candidate while a newly dropped entry is still being extracted', async () => {
    render(<TemporaryDatasetUpload dataType="text" {...props} />);
    await drop([new File(['old'], 'old.zip')]);
    expect(await screen.findByText('old.zip')).toBeInTheDocument();
    let finishRead: (entries: unknown[]) => void = () => undefined;
    const readEntries = vi.fn((done: (entries: unknown[]) => void) => {
        if (readEntries.mock.calls.length === 1) finishRead = done; else done([]);
    });
    const directory = { isDirectory: true, createReader: () => ({ readEntries }) };
    await act(async () => { fireEvent.drop(screen.getByRole('button', { name: 'finetune.localUploadDropHint' }), { dataTransfer: {
        items: [{ kind: 'file', type: '', webkitGetAsEntry: () => directory }], types: ['Files'],
    } }); });
    await waitFor(() => expect(readEntries).toHaveBeenCalledOnce());
    expect(uploadButton()).toBeDisabled();
    fireEvent.click(uploadButton());
    expect(uploadTrainingFile).not.toHaveBeenCalled();
    await act(async () => { finishRead([{ isDirectory: false, fullPath: '/folder/wrong.csv', file: (done: (file: File) => void) => done(new File(['wrong'], 'wrong.csv')) }]); });
    expect(await screen.findByRole('alert')).toHaveTextContent('finetune.localUploadFormatError');
    expect(screen.queryByText('old.zip')).not.toBeInTheDocument();
});

it.each(['older.zip', 'wrong.csv'])('keeps the latest selection when an older extracted %s arrives later', async name => {
    render(<TemporaryDatasetUpload dataType="text" {...props} />);
    let finishRead: (entries: unknown[]) => void = () => undefined;
    const readEntries = vi.fn((done: (entries: unknown[]) => void) => {
        if (readEntries.mock.calls.length === 1) finishRead = done; else done([]);
    });
    const directory = { isDirectory: true, createReader: () => ({ readEntries }) };
    await act(async () => { fireEvent.drop(screen.getByRole('button', { name: 'finetune.localUploadDropHint' }), { dataTransfer: {
        items: [{ kind: 'file', type: '', webkitGetAsEntry: () => directory }], types: ['Files'],
    } }); });
    await waitFor(() => expect(readEntries).toHaveBeenCalledOnce());
    await drop([new File(['latest'], 'latest.zip')]);
    expect(await screen.findByText('latest.zip')).toBeInTheDocument();
    await act(async () => { finishRead([{ isDirectory: false, fullPath: `/folder/${name}`, file: (done: (file: File) => void) => done(new File(['old'], name)) }]); });
    expect(screen.getByText('latest.zip')).toBeInTheDocument();
    expect(screen.queryByText(name)).not.toBeInTheDocument();
    expect(uploadButton()).toBeEnabled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it.each([['train.json', 200 * 1024 ** 2], ['train.jsonl', 200 * 1024 ** 2], ['train.zip', 2 * 1024 ** 3]])('keeps the exact upload limit inclusive for %s', async (name, size) => {
    render(<TemporaryDatasetUpload dataType="text" {...props} />);
    const file = new File(['contents'], name);
    Object.defineProperty(file, 'size', { value: size });
    await drop([file]);
    expect(await screen.findByText(name)).toBeInTheDocument();
    expect(uploadButton()).toBeEnabled();
    await drop([Object.defineProperty(new File(['too large'], name), 'size', { value: size + 1 })]);
    expect(screen.getByRole('alert')).toHaveTextContent('finetune.datasetUploadSizeLimit');
    expect(screen.queryByText(name)).not.toBeInTheDocument();
    expect(uploadButton()).toBeDisabled();
    expect(uploadTrainingFile).not.toHaveBeenCalled();
});

it('locks selection, duplicate submission and closing during upload, then preserves an error for retry', async () => {
    let reportProgress: (value: number) => void = () => undefined;
    let rejectUpload: (failure: Error) => void = () => undefined;
    vi.mocked(uploadTrainingFile).mockImplementationOnce((_file, onProgress) => {
        reportProgress = onProgress || (() => undefined);
        return new Promise((_resolve, reject) => { rejectUpload = reject; });
    });
    render(<TemporaryDatasetUpload dataType="text" {...props} />);
    const file = new File(['train'], 'train.json', { type: 'application/json' });
    await drop([file]);
    fireEvent.click(uploadButton());
    await act(async () => { reportProgress(37); });
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '37');
    expect(screen.getByRole('status')).toHaveTextContent('37%');
    expect(input()).toBeDisabled();
    for (const name of ['finetune.datasetImportAndCheck', 'finetune.localUploadReplace', 'finetune.localUploadRemove', 'bs:cancel']) {
        expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    fireEvent.click(uploadButton());
    await drop([new File(['other'], 'other.zip')]);
    await userEvent.setup().keyboard('{Escape}');
    expect(uploadTrainingFile).toHaveBeenCalledOnce();
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
    await act(async () => { reportProgress(100); });
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
    for (const name of ['finetune.datasetImportAndCheck', 'finetune.localUploadReplace', 'finetune.localUploadRemove', 'bs:cancel']) {
        expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    expect(props.onImported).not.toHaveBeenCalled();
    expect(props.onClose).not.toHaveBeenCalled();
    await act(async () => { rejectUpload(new Error('Sample 3: missing answer')); });
    expect(await screen.findByRole('alert')).toHaveTextContent('Sample 3: missing answer');
    expect(screen.getByText('train.json')).toBeInTheDocument();
    expect(uploadButton()).toBeEnabled();
    fireEvent.click(uploadButton());
    await waitFor(() => expect(props.onImported).toHaveBeenCalledWith(result));
    expect(uploadTrainingFile).toHaveBeenNthCalledWith(2, file, expect.any(Function));
    expect(props.onClose).toHaveBeenCalledOnce();
    expect(props.onBusyChange.mock.calls).toEqual([[true], [false], [true], [false]]);
});

it('ignores upload progress and completion after its dialog is unmounted', async () => {
    let reportProgress: (value: number) => void = () => undefined;
    let complete: (value: TrainingFile) => void = () => undefined;
    vi.mocked(uploadTrainingFile).mockImplementationOnce((_file, onProgress) => {
        reportProgress = onProgress || (() => undefined);
        return new Promise(resolve => { complete = resolve; });
    });
    const view = render(<TemporaryDatasetUpload dataType="text" {...props} />);
    await drop([new File(['train'], 'train.json')]);
    fireEvent.click(uploadButton());
    view.unmount();
    await act(async () => { reportProgress(100); complete(result); });
    expect(props.onImported).not.toHaveBeenCalled();
    expect(props.onClose).not.toHaveBeenCalled();
    expect(props.onBusyChange.mock.calls).toEqual([[true], [false]]);
});
