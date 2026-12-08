import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useDropzone, type DropEvent, type FileError, type FileRejection } from 'react-dropzone';
import { formatArtifactSize } from './TrainingArtifacts';

interface Props {
    id: string;
    label: string;
    kind: 'text' | 'package' | 'manifest';
    file?: File;
    disabled?: boolean;
    onChange: (file?: File) => void;
}

export function DatasetFileUpload({ id, label, kind, file, disabled = false, onChange }: Props) {
    const { t } = useTranslation('model');
    const [error, setError] = useState('');
    const active = useRef(true);
    const disabledRef = useRef(disabled);
    disabledRef.current = disabled;
    const selectionEvent = useRef<DropEvent>();
    useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
    const formats = kind === 'manifest' ? 'JSON / JSONL' : kind === 'text' ? 'JSON / JSONL / ZIP' : 'ZIP';
    const validateFile = (picked: File): FileError | null => {
        const pattern = kind === 'manifest' ? /\.jsonl?$/i : kind === 'text' ? /\.(jsonl?|zip)$/i : /\.zip$/i;
        if (!pattern.test(picked.name)) return { code: 'file-invalid-type', message: t('finetune.localUploadFormatError', { formats }) };
        const limit = kind === 'manifest' ? 20 * 1024 ** 2 : /\.jsonl?$/i.test(picked.name) ? 200 * 1024 ** 2 : 2 * 1024 ** 3;
        return picked.size > limit ? { code: 'file-too-large', message: t(kind === 'manifest' ? 'finetune.datasetManifestSizeLimit' : 'finetune.datasetUploadSizeLimit') } : null;
    };
    const handleSelectionStart = (event: DropEvent) => {
        if (disabledRef.current || !active.current) return;
        selectionEvent.current = event;
        onChange(undefined);
        setError('');
    };
    const handleDrop = (accepted: File[], rejected: FileRejection[], event: DropEvent) => {
        if (!active.current || disabledRef.current || selectionEvent.current !== event) return;
        if (accepted.length + rejected.length > 1 || rejected.length) {
            onChange(undefined);
            setError(accepted.length + rejected.length > 1 ? t('finetune.localUploadSingleFile')
                : rejected[0].errors.some(item => item.code === 'file-too-large')
                    ? t(kind === 'manifest' ? 'finetune.datasetManifestSizeLimit' : 'finetune.datasetUploadSizeLimit')
                    : t('finetune.localUploadFormatError', { formats }));
            return;
        }
        if (!accepted[0]) return;
        onChange(accepted[0]); setError('');
    };
    const { getRootProps, getInputProps, isDragActive, open } = useDropzone({
        accept: kind === 'package' ? { 'application/zip': ['.zip'] } : {
            'application/json': ['.json'], 'application/x-ndjson': ['.jsonl'], ...(kind === 'text' ? { 'application/zip': ['.zip'] } : {}),
        },
        multiple: false, disabled, useFsAccessApi: false, validator: validateFile, onDrop: handleDrop,
    });
    return <div className="space-y-3 min-w-0">
        <div {...getRootProps({ role: 'button', 'aria-label': t('finetune.localUploadDropHint'), 'aria-describedby': `${id}-formats`, 'aria-disabled': disabled,
            // File extraction is asynchronous; a new drop must invalidate the previous candidate immediately.
            onDrop: event => { if (Array.from(event.dataTransfer.types).includes('Files')) handleSelectionStart(event); } })}
            className={`group flex min-h-36 flex-col items-center justify-center gap-3 rounded-lg border border-dashed px-6 py-5 text-center transition-colors ${disabled ? 'cursor-not-allowed border-border-base bg-muted/40' : isDragActive ? 'cursor-pointer border-primary bg-primary/5' : 'cursor-pointer border-border-deep bg-fill-1 hover:border-primary hover:bg-muted/40'}`}>
            <input {...getInputProps({ id, 'aria-label': label, disabled,
                onChange: event => { if (event.target.files?.length) handleSelectionStart(event); } })} />
            <Outlined.Upload aria-hidden className="size-8 text-muted-foreground" />
            <p className="text-sm text-foreground">{t(isDragActive ? 'finetune.localUploadDropActive' : 'finetune.localUploadDropHint')}</p>
            <p id={`${id}-formats`} className="text-xs text-muted-foreground">{t(kind === 'manifest' ? 'finetune.localUploadManifestFormats' : kind === 'text' ? 'finetune.localUploadTextFormats' : 'finetune.localUploadPackageFormats')}</p>
        </div>
        {file && <div className="flex flex-wrap items-center gap-3 rounded-lg border bg-muted/40 p-3">
            <div className="flex min-w-0 flex-1 basis-48 items-center gap-3"><Outlined.File aria-hidden className="size-6 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1"><p className="break-all text-sm font-medium">{file.name}</p><p className="text-xs text-muted-foreground">{formatArtifactSize(file.size)}</p></div>
            </div>
            <div className="flex flex-wrap gap-2"><Button type="button" variant="text" color="default" size="small" disabled={disabled} onClick={open}>{t('finetune.localUploadReplace')}</Button>
                <Button type="button" variant="text" color="default" size="small" disabled={disabled} onClick={() => { selectionEvent.current = undefined; onChange(undefined); setError(''); }}>{t('finetune.localUploadRemove')}</Button>
            </div>
        </div>}
        {error && <p role="alert" className="text-sm text-red-500 break-words">{error}</p>}
    </div>;
}
