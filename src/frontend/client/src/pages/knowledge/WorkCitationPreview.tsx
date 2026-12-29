import { useEffect, useRef, useState } from 'react';
import { CitationDocumentPreview } from '@bisheng/chat/citation-views';
import type { CitationServices } from '@bisheng/chat/citations';
import { platformAuth } from '~/api/request';
import { redeemWorkCitation } from '~/api/workCitationPreview';
import { useLocalize } from '~/hooks';
import FilePreview from './FilePreview';

type Redemption = Awaited<ReturnType<typeof redeemWorkCitation>>;

async function consumeFragment(): Promise<Redemption> {
  const ticket = /^#ticket=([A-Za-z0-9_-]{43})$/.exec(location.hash)?.[1];
  history.replaceState(history.state, '', location.pathname + location.search);
  if (!ticket) return { reason: 'unavailable' };
  return redeemWorkCitation(ticket).catch(() => ({ reason: 'retryable' }));
}

export function WorkCitationPreview() {
  const localize = useLocalize();
  const request = useRef<Promise<Redemption>>();
  const [result, setResult] = useState<Redemption>();

  useEffect(() => {
    let active = true;
    // React StrictMode can restart effects, but the credential is single-use.
    request.current ??= consumeFragment();
    void request.current.then(grant => { if (active) setResult(grant); });
    const dismiss = () => {
      if (window.parent !== window) window.parent.postMessage({ type: 'work-citation:close' }, location.origin);
    };
    const unsubscribe = platformAuth.subscribe(event => {
      if (!event || event.type === 'refresh') return;
      active = false;
      request.current = undefined;
      setResult({ reason: 'forbidden' });
      dismiss();
    });
    const close = (event: KeyboardEvent) => {
      if (event.key === 'Escape') dismiss();
    };
    window.addEventListener('keydown', close, true);
    return () => {
      active = false;
      unsubscribe();
      window.removeEventListener('keydown', close, true);
    };
  }, []);

  if (!result || 'reason' in result) {
    const key = !result ? 'shared:citations.com_citation.preview_loading'
      : result.reason === 'expired' ? 'work_citation.expired'
      : result.reason === 'retryable' ? 'work_citation.retryable'
      : result.reason === 'forbidden' ? 'work_citation.forbidden'
      : 'shared:citations.com_citation.preview_unavailable';
    return <main role="status" className="flex h-dvh items-center justify-center p-4 text-body text-text-2">
      {localize(key)}
    </main>;
  }

  const { detail, itemId, page, previewUrl, versionState } = result;
  const same = versionState === 'same';
  const payload = detail.sourcePayload;
  const item = payload?.items?.[0];
  const path = [payload?.knowledgeName, ...(payload?.folderPath ?? []),
    same && page ? localize('shared:app_chat.page', { 0: page }) : null].filter(Boolean).join(' / ');
  const services: CitationServices = {
    scopeKey: 'work-preview',
    localize,
    resolveDocumentUrls: async () => ({ previewUrl, originalUrl: '' }),
    getCitationDetail: async () => null,
    resolveCitationDetails: async () => [],
    getCitationUnresolvedReason: () => undefined,
    openArticle: () => undefined,
    download: () => undefined,
  };

  return <main className="flex h-dvh flex-col">
    {path && <div className="truncate border-b border-border-base px-4 py-2 text-body-sm text-text-2" title={path}>
      {path}
    </div>}
    <CitationDocumentPreview
      preview={{ detail, itemId, locateChunk: same }}
      services={services}
      renderFile={props => {
        const pdf = props.fileType === 'pdf';
        const initialPage = same && pdf && !props.targetBBox ? page : null;
        const note = !same ? (versionState === 'changed' ? 'work_citation.changed' : 'work_citation.unknown')
          : pdf && !props.targetBBox && !page ? 'shared:citations.com_citation.locate_missed' : null;
        return <>
          {note && <div role="status" className="max-h-40 shrink-0 overflow-auto border-b border-border-base px-4 py-3 text-body-sm">
            <p className="font-medium text-text-1">{localize(note)}</p>
            <p className="mt-1 whitespace-pre-wrap break-words text-text-2">{item?.content || item?.snippet}</p>
          </div>}
          <div className="min-h-0 flex-1">
            <FilePreview {...props} initialPage={initialPage} allowDownload={false} />
          </div>
        </>;
      }}
    />
  </main>;
}
