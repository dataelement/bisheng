import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError } from '@bisheng/api-client';
import { DatasetImportDialog } from './DatasetImportDialog';
import { importTrainingDataset, uploadCatalogDataset } from '@/controllers/API/finetuneDatasets';
import type { TrainingFile } from '@/controllers/API/finetuneV2';

vi.mock('@/controllers/API/finetuneDatasets', () => ({ uploadCatalogDataset: vi.fn(), importTrainingDataset: vi.fn(), importQADataset: vi.fn() }));
vi.mock('@/components/bs-comp/selectComponent/QaKnowledgeSelect', () => ({ QaKnowledgeSelect: () => null }));
const result: TrainingFile = { id: 'saved', url: 'saved.json', name: 'dataset', num: 1,
    dataset_report: { data_type: 'text', samples: 1, media: 0, sha256: 'hash', validated: true } };
const submit = () => screen.getByRole('button', { name: 'finetune.datasetImportAndCheck' });
const callbacks = { onClose: vi.fn(), onImported: vi.fn(), onBusyChange: vi.fn() };
beforeEach(() => { vi.resetAllMocks(); vi.mocked(uploadCatalogDataset).mockResolvedValue(result); vi.mocked(importTrainingDataset).mockResolvedValue(result); });
afterEach(cleanup);

async function choose(file: File, label = 'finetune.uploadDataset') {
    await act(async () => { fireEvent.change(screen.getByLabelText(label), { target: { files: [file] } }); });
}

function inlineS3() {
    fireEvent.click(screen.getByRole('radio', { name: 'finetune.datasetSource_s3' }));
    for (const [label, value] of Object.entries({ datasetImportName: 'remote', datasetEndpoint: 'https://objects.example.com', datasetConnection_bucket: 'training' })) {
        fireEvent.change(screen.getByLabelText(`finetune.${label}`), { target: { value } });
    }
    fireEvent.click(screen.getByRole('radio', { name: 'finetune.datasetManifest_local' }));
}

it('reuses the drag and drop file picker and imports only after confirmation', async () => {
    render(<DatasetImportDialog dataType="text" {...callbacks} />);
    expect(submit()).toBeDisabled();
    const file = new File(['sample'], 'train.json');
    await act(async () => { fireEvent.drop(screen.getByRole('button', { name: 'finetune.localUploadDropHint' }), { dataTransfer: {
        files: [file], types: ['Files'], items: [{ kind: 'file', type: '', getAsFile: () => file }],
    } }); });
    expect(await screen.findByText('train.json')).toBeInTheDocument();
    expect(screen.getByText('6 B')).toBeInTheDocument();
    expect(uploadCatalogDataset).not.toHaveBeenCalled();
    fireEvent.click(submit());
    await waitFor(() => expect(callbacks.onImported).toHaveBeenCalledWith(result));
    expect(uploadCatalogDataset).toHaveBeenCalledWith(file, 'text', 'train.json', expect.any(Function));
});

it('keeps the inline manifest limit at 20 MiB and rejects ZIP before submitting', async () => {
    render(<DatasetImportDialog dataType="text" {...callbacks} />); inlineS3();
    const label = 'finetune.datasetLocalManifest';
    const exact = Object.defineProperty(new File(['rows'], 'train.jsonl'), 'size', { value: 20 * 1024 ** 2 });
    await choose(exact, label);
    expect(submit()).toBeEnabled();
    await choose(Object.defineProperty(new File(['rows'], 'large.jsonl'), 'size', { value: 20 * 1024 ** 2 + 1 }), label);
    expect(screen.getByRole('alert')).toHaveTextContent('finetune.datasetManifestSizeLimit');
    expect(submit()).toBeDisabled();
    expect(screen.queryByText('train.jsonl')).not.toBeInTheDocument();
    await choose(new File(['zip'], 'package.zip'), label);
    expect(screen.getByRole('alert')).toHaveTextContent('finetune.localUploadFormatError');
    expect(submit()).toBeDisabled();
    const file = new File(['rows'], 'valid.jsonl');
    Object.defineProperty(file, 'text', { value: async () => 'rows' });
    await choose(file, label);
    fireEvent.click(submit());
    await waitFor(() => expect(importTrainingDataset).toHaveBeenCalledOnce());
    expect(importTrainingDataset).toHaveBeenCalledWith(expect.objectContaining({ manifest_text: 'rows', manifest_filename: 'valid.jsonl' }));
    expect(uploadCatalogDataset).not.toHaveBeenCalled();
});

it('shows the actual JSONL line returned by the service and keeps the file for retry', async () => {
    vi.mocked(uploadCatalogDataset).mockRejectedValueOnce(new ApiError({}, { message: 'Invalid dataset', envelope: { status_code: 10129, status_message: 'JSONL line 2, column 14: Expecting value' } }));
    render(<DatasetImportDialog dataType="text" {...callbacks} />);
    await choose(new File(['rows'], 'train.jsonl'));
    fireEvent.click(submit());
    expect(await screen.findByRole('alert')).toHaveTextContent('JSONL line 2, column 14');
    expect(screen.getByText('train.jsonl')).toBeInTheDocument();
    expect(callbacks.onImported).not.toHaveBeenCalled();
    fireEvent.click(submit());
    await waitFor(() => expect(callbacks.onImported).toHaveBeenCalledOnce());
});

it('locks file actions and closing until validation finishes even after upload reaches 100%', async () => {
    let complete!: (value: TrainingFile) => void;
    let progress!: (value: number) => void;
    vi.mocked(uploadCatalogDataset).mockImplementationOnce((_file, _type, _name, onProgress) => {
        progress = onProgress!; return new Promise(resolve => { complete = resolve; });
    });
    render(<DatasetImportDialog dataType="text" {...callbacks} />);
    await choose(new File(['data'], 'train.json'));
    fireEvent.click(submit());
    await act(async () => { progress(100); });
    expect(screen.getByRole('status')).toHaveTextContent('finetune.datasetImportChecking');
    for (const name of ['finetune.localUploadReplace', 'finetune.localUploadRemove', 'finetune.datasetImportAndCheck', 'bs:cancel']) {
        expect(screen.getByRole('button', { name })).toBeDisabled();
    }
    expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    fireEvent.click(submit());
    expect(callbacks.onClose).not.toHaveBeenCalled();
    expect(uploadCatalogDataset).toHaveBeenCalledOnce();
    await act(async () => { complete(result); });
    expect(callbacks.onClose).toHaveBeenCalledOnce();
    expect(callbacks.onBusyChange.mock.calls).toEqual([[true], [false]]);
});

it('clears a local candidate when changing the source and does not submit it as an inline manifest', async () => {
    render(<DatasetImportDialog dataType="text" {...callbacks} />);
    await choose(new File(['rows'], 'old.json'));
    inlineS3();
    expect(screen.queryByText('old.json')).not.toBeInTheDocument();
    expect(submit()).toBeDisabled();
    fireEvent.click(submit());
    expect(importTrainingDataset).not.toHaveBeenCalled();
});
