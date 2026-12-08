import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@bisheng/ui';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/bs-ui/dialog';
import { Progress } from '@/components/bs-ui/progress';
import { TrainingDataType, TrainingFile, uploadTrainingFile } from '@/controllers/API/finetuneV2';
import { safeDatasetImportError } from './DatasetImportDialog';
import { DatasetFileUpload } from './DatasetFileUpload';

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
    useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
    const handleUpload = async () => {
        if (uploading.current) return;
        setError('');
        if (!file) { setError(t('finetune.datasetChooseFile')); return; }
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
                <DatasetFileUpload id="temporary-dataset" label={t('finetune.uploadDataset')} kind={dataType === 'text' ? 'text' : 'package'} file={file} disabled={busy}
                    onChange={value => { setFile(value); setError(''); setProgress(undefined); }} />
                {busy && <div role="status" className="space-y-2"><p className="flex justify-between gap-3 text-sm text-muted-foreground"><span>{t('finetune.uploadChecking')}</span><span>{progress ?? 0}%</span></p><Progress value={progress ?? 0} aria-label={t('finetune.uploadChecking')} /></div>}
                {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
                <div className="flex justify-end gap-3"><Button variant="outlined" color="default" disabled={busy} onClick={onClose}>{t('bs:cancel')}</Button><Button disabled={busy || !file} loading={busy} onClick={() => void handleUpload()}>{t('finetune.datasetImportAndCheck')}</Button></div>
            </div>
        </DialogContent>
    </Dialog>;
}
