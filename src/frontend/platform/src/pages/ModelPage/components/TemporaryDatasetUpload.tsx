import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useDropzone, type DropEvent, type FileError, type FileRejection } from 'react-dropzone';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/bs-ui/dialog';
import { Progress } from '@/components/bs-ui/progress';
import { TrainingDataType, TrainingFile, uploadTrainingFile } from '@/controllers/API/finetuneV2';
import { safeDatasetImportError } from './DatasetImportDialog';
import { formatArtifactSize } from './TrainingArtifacts';

interface Props {
    dataType: TrainingDataType;
    onClose: () => void;
    onImported: (file: TrainingFile) => void;
    onBusyChange?: (busy: boolean) => void;
}
export function TemporaryDatasetUpload({ dataType, onClose, onImported, onBusyChange }: Props) {
    const { t } = useTranslation('model');
    const [file, setFile] = useState<File>();
    const [busy, setBusy] = useState(false);
    const [progress, setProgress] = useState<number>();
    const [error, setError] = useState('');
    const active = useRef(true);
    const uploading = useRef(false);
    const selectionEvent = useRef<DropEvent>();
    useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
    const formats = dataType === 'text' ? 'JSON / JSONL / ZIP' : 'ZIP';
    const validateFile = (picked: File): FileError | null => {
        if (!(dataType === 'text' ? /\.(jsonl?|zip)$/i : /\.zip$/i).test(picked.name)) {
            return { code: 'file-invalid-type', message: t('finetune.localUploadFormatError', { formats }) };
        }
        const limit = /\.jsonl?$/i.test(picked.name) ? 200 * 1024 ** 2 : 2 * 1024 ** 3;
        return picked.size > limit ? { code: 'file-too-large', message: t('finetune.datasetUploadSizeLimit') } : null;
    };
    const handleSelectionStart = (event: DropEvent) => {
        if (uploading.current || !active.current) return;
        selectionEvent.current = event;
        setFile(undefined);
    };
    const handleDrop = (accepted: File[], rejected: FileRejection[], event: DropEvent) => {
        if (!active.current || uploading.current || selectionEvent.current !== event) return;
        if (accepted.length + rejected.length > 1 || rejected.length) {
            setFile(undefined); setProgress(undefined);
            setError(accepted.length + rejected.length > 1 ? t('finetune.localUploadSingleFile')
                : rejected[0].errors.some(item => item.code === 'file-too-large') ? t('finetune.datasetUploadSizeLimit')
                    : t('finetune.localUploadFormatError', { formats }));
            return;
        }
        if (!accepted[0]) return;
        setFile(accepted[0]); setProgress(undefined); setError('');
    };
    const { getRootProps, getInputProps, isDragActive, open } = useDropzone({
        accept: dataType === 'text' ? { 'application/json': ['.json'], 'application/x-ndjson': ['.jsonl'], 'application/zip': ['.zip'] }
            : { 'application/zip': ['.zip'] },
        multiple: false, disabled: busy, useFsAccessApi: false, validator: validateFile, onDrop: handleDrop,
    });
    const handleUpload = async () => {
        if (uploading.current) return;
        setError('');
        if (!file) { setError(t('finetune.datasetChooseFile')); return; }
        const failure = validateFile(file);
        if (failure) { setError(failure.message); return; }
        uploading.current = true;
        setBusy(true); setProgress(0); onBusyChange?.(true);
        try {
            const result = await uploadTrainingFile(file, value => { if (active.current) setProgress(value); });
            if (!active.current) return;
            if (result.dataset_report.data_type !== dataType) { setError(t('finetune.datasetTypeMismatch')); return; }
            onImported(result); onClose();
        } catch (failure) {
            if (active.current) setError(safeDatasetImportError(failure, { endpoint: '' }, t('finetune.datasetImportFailed'), t('finetune.datasetErrorDetail')));
        } finally {
            uploading.current = false;
            if (active.current) { setBusy(false); setProgress(undefined); }
            onBusyChange?.(false);
        }
    };
    return <Dialog open onOpenChange={value => { if (!value && !busy) onClose(); }}>
        <DialogContent className="max-w-[600px]" close={!busy} onEscapeKeyDown={event => { if (busy) event.preventDefault(); }} onInteractOutside={event => event.preventDefault()}>
            <DialogHeader><DialogTitle>{t('finetune.temporaryUpload')}</DialogTitle><DialogDescription>{t('finetune.temporaryUploadHint')}</DialogDescription></DialogHeader>
            <div className="space-y-4">
                <div {...getRootProps({ role: 'button', 'aria-label': t('finetune.localUploadDropHint'), 'aria-describedby': 'temporary-dataset-formats', 'aria-disabled': busy,
                    // Directory entries may take time to extract; never submit the previous file during that wait.
                    onDrop: event => { if (Array.from(event.dataTransfer.types).includes('Files')) handleSelectionStart(event); } })}
                    className={`group flex min-h-36 flex-col items-center justify-center gap-3 rounded-lg border border-dashed px-6 py-5 text-center transition-colors ${busy ? 'cursor-not-allowed border-border-base bg-muted/40' : isDragActive ? 'cursor-pointer border-primary bg-primary/5' : 'cursor-pointer border-border-deep bg-fill-1 hover:border-primary hover:bg-muted/40'}`}>
                    <input {...getInputProps({ id: 'temporary-dataset', 'aria-label': t('finetune.uploadDataset'), disabled: busy,
                        onChange: event => { if (event.target.files?.length) handleSelectionStart(event); } })} />
                    <Outlined.Upload aria-hidden className="size-8 text-muted-foreground" />
                    <p className="text-sm text-foreground">{t(isDragActive ? 'finetune.localUploadDropActive' : 'finetune.localUploadDropHint')}</p>
                    <p id="temporary-dataset-formats" className="text-xs text-muted-foreground">{t(dataType === 'text' ? 'finetune.localUploadTextFormats' : 'finetune.localUploadPackageFormats')}</p>
                </div>
                {file && <div className="flex flex-wrap items-center gap-3 rounded-lg border bg-muted/40 p-3">
                    <div className="flex min-w-0 flex-1 basis-48 items-center gap-3"><Outlined.File aria-hidden className="size-6 shrink-0 text-muted-foreground" />
                        <div className="min-w-0 flex-1"><p className="break-all text-sm font-medium">{file.name}</p><p className="text-xs text-muted-foreground">{formatArtifactSize(file.size)}</p></div>
                    </div>
                    <div className="flex flex-wrap gap-2"><Button type="button" variant="text" color="default" size="small" disabled={busy} onClick={open}>{t('finetune.localUploadReplace')}</Button>
                        <Button type="button" variant="text" color="default" size="small" disabled={busy} onClick={() => { selectionEvent.current = undefined; setFile(undefined); setError(''); setProgress(undefined); }}>{t('finetune.localUploadRemove')}</Button>
                    </div>
                </div>}
                {busy && <div role="status" className="space-y-2"><p className="flex justify-between gap-3 text-sm text-muted-foreground"><span>{t('finetune.uploadChecking')}</span><span>{progress ?? 0}%</span></p><Progress value={progress ?? 0} aria-label={t('finetune.uploadChecking')} /></div>}
                {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
                <div className="flex justify-end gap-3"><Button variant="outlined" color="default" disabled={busy} onClick={onClose}>{t('bs:cancel')}</Button><Button disabled={busy || !file} loading={busy} onClick={() => void handleUpload()}>{t('finetune.datasetImportAndCheck')}</Button></div>
            </div>
        </DialogContent>
    </Dialog>;
}
