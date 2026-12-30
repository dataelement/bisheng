import { Button, Modal, Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useEffect, useState } from 'react';
import useLocalize from '~/hooks/useLocalize';
import { isReadyImage, referenceKey, type ReferenceImage, type SelectedImage } from './imageReferences';

interface ImageReferenceStripProps {
  files: SelectedImage[];
  choices: ReferenceImage[];
  disabled: boolean;
  onAdd: (file: SelectedImage) => void;
  onMove: (id: string, offset: -1 | 1) => void;
  onRemove: (id: string) => void;
}

type Preview = {
  url: string;
  blob?: Blob;
  filePath?: string;
  contentHash?: string;
};

async function loadPreview(image: ReferenceImage, signal: AbortSignal): Promise<Preview> {
  if (image.artifact) {
    const { resolveArtifactFileUrl } = await import('~/components/Linsight/Artifacts/artifactUtils');
    return { url: await resolveArtifactFileUrl(image.artifact, image.artifact.versionId ?? '') };
  }
  const { getAssistantRuntimeFile, getAssistantRuntimeFileContent } = await import('~/api/assistantRuntime');
  const metadata = await getAssistantRuntimeFile(image.id);
  if (metadata.file_id !== image.id || metadata.file_name !== image.name ||
      metadata.warning === 'format_mismatch' ||
      (image.contentHash && image.contentHash !== metadata.content_hash)) throw new Error();
  const blob = await getAssistantRuntimeFileContent(image.id, signal);
  return { url: '', blob, filePath: metadata.file_url, contentHash: metadata.content_hash };
}

function Candidate({ image, selected, onAdd }: {
  image: ReferenceImage;
  selected: boolean;
  onAdd: (file: SelectedImage) => void;
}) {
  const t = useLocalize();
  const [preview, setPreview] = useState<Preview>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl = '';
    setPreview(undefined);
    setFailed(false);
    loadPreview(image, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      if (value.blob) objectUrl = URL.createObjectURL(value.blob);
      setPreview({ ...value, url: objectUrl || value.url });
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [image]);

  return <div className="flex items-center gap-3 py-2">
    <div className="size-14 shrink-0 overflow-hidden rounded-lg bg-fill-1">
      {preview && !failed && <img className="size-full object-contain" alt="" referrerPolicy="no-referrer"
        src={preview.url} onError={() => setFailed(true)} />}
    </div>
    <div className="min-w-0 flex-1 break-words text-body">
      <p>{image.name}</p>
      <p className="text-body-sm text-text-3">
        {[t('imageReferences.' + image.source), image.directory].filter(Boolean).join(' · ')}
      </p>
      {failed && <p className="text-body-sm">{t('imageReferences.unavailable')}</p>}
    </div>
    <Button disabled={!preview || failed || selected} color="default" variant="outlined" onClick={() => {
      if (!preview) return;
      onAdd({
        id: referenceKey(image), name: image.name, image, fileId: image.id,
        filePath: preview.filePath, content_hash: preview.contentHash,
        previewUrl: preview.blob ? URL.createObjectURL(preview.blob) : preview.url,
      });
    }}>{t(selected ? 'imageReferences.selected' : 'imageReferences.add')}</Button>
  </div>;
}

export function ImageReferenceStrip({ files, choices, disabled, onAdd, onMove, onRemove }: ImageReferenceStripProps) {
  const t = useLocalize();
  const [open, setOpen] = useState(false);
  const images = files.filter(isReadyImage);
  if (!images.length && !choices.length) return null;
  return <div className="min-w-0 space-y-1 px-3 py-1">
    {!!images.length && <>
      <div className="flex min-w-0 gap-2 overflow-x-auto">
        {images.map((file, index) => {
          const imageNumber = t('imageReferences.number', { number: index + 1 });
          const origin = t('imageReferences.' + (file.image?.source ?? 'upload'));
          const detail = file.image?.directory ?? file.relativePath?.split('/').slice(0, -1).join('/');
          const title = [origin, detail, file.name].filter(Boolean).join(' · ');
          return <div key={file.id} className="flex w-56 shrink-0 items-center gap-2 rounded-lg border border-border-base p-2">
            {file.previewUrl && <img src={file.previewUrl} referrerPolicy="no-referrer" alt={imageNumber}
              className="size-12 rounded-md bg-fill-1 object-contain" />}
            <div className="min-w-0 flex-1 text-body-sm" title={title}>
              <p className="truncate text-text-1">{imageNumber} · {file.name}</p>
              <p className="truncate text-caption text-text-3">{[origin, detail].filter(Boolean).join(' · ')}</p>
              <div className="flex gap-1">
                {images.length > 1 && ([-1, 1] as const).map(offset => {
                  const label = t(offset < 0 ? 'imageReferences.earlier' : 'imageReferences.later');
                  return <Tooltip key={offset} content={label}>
                    <Button iconOnly size="small" variant="text" color="default" aria-label={imageNumber + ' · ' + label}
                      disabled={disabled || !images[index + offset]} onClick={() => onMove(file.id, offset)}>
                      {offset < 0 ? <Outlined.ArrowLeft /> : <Outlined.ArrowRight />}
                    </Button>
                  </Tooltip>;
                })}
                <Tooltip content={t('imageReferences.remove')}>
                  <Button iconOnly size="small" variant="text" color="default" aria-label={imageNumber + ' · ' + t('imageReferences.remove')}
                    disabled={disabled} onClick={() => onRemove(file.id)}><Outlined.Close /></Button>
                </Tooltip>
              </div>
            </div>
          </div>;
        })}
      </div>
      <p className="text-caption text-text-3">{t('imageReferences.notice')}</p>
    </>}
    {!!choices.length && <Button variant="text" size="small" disabled={disabled} onClick={() => setOpen(true)}>
      {t('imageReferences.choose')}
    </Button>}
    {open && <Modal open onOpenChange={setOpen} title={t('imageReferences.choose')}
      closeLabel={t('imageReferences.close')} description={t('imageReferences.notice')}
      footer={<Button onClick={() => setOpen(false)}>{t('imageReferences.done')}</Button>}>
      {choices.map(image => <Candidate key={referenceKey(image)} image={image}
        selected={disabled || images.some(file => file.id === referenceKey(image))}
        onAdd={onAdd} />)}
    </Modal>}
  </div>;
}
