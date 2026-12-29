import type { ChatCitation } from '@bisheng/chat/citations';
import http from '~/api/request';

type PreviewResult = {
  detail: ChatCitation;
  itemId: string;
  versionState: 'same' | 'changed' | 'unknown';
  previewUrl: string;
  page: number | null;
} | { reason: 'expired' | 'forbidden' | 'unavailable' | 'retryable' };

export async function redeemWorkCitation(ticket: string): Promise<PreviewResult> {
  const response: { data: PreviewResult } = await http.post(
    '/api/v1/citations/work-preview/redeem',
    { ticket },
    { skip403Redirect: true, showError: false },
  );
  const result = response.data;
  if ('reason' in result) return { reason: result.reason };

  // Shared readers may fall back to the first item. A grant must identify exactly one.
  const payload = result.detail?.sourcePayload;
  const item = payload?.items?.find(entry => entry.itemId === result.itemId);
  const raw = result.previewUrl;
  if (!result.itemId || !item || !raw || !/^(?:https?:\/\/|\/(?!\/))/i.test(raw) || raw.includes('\\')) {
    return { reason: 'unavailable' };
  }
  const url = new URL(raw, location.origin);
  if (url.username || url.password) return { reason: 'unavailable' };
  // Both platform nginx and the standalone Work proxy serve /workspace/object/.
  // Keep the signed query intact and retain a possible enterprise deployment prefix.
  if (url.origin === location.origin && url.pathname.startsWith('/object/')) {
    const workspace = location.pathname.replace(/\/knowledge\/work-citation\/?$/, '');
    url.pathname = workspace + url.pathname;
  }
  return {
    ...result,
    previewUrl: url.href,
    page: result.page && Number.isInteger(result.page) && result.page > 0 ? result.page : null,
    detail: { ...result.detail, sourcePayload: { ...payload, items: [item] } },
  };
}
