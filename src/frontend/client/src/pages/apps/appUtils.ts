import type { AppConversation, AppItem, ConversationGroup } from '~/@types/app';
import { dateKeys } from '~/utils/convos';
import { EXTERNAL_APP_FLOW_TYPE, HOSTED_APP_FLOW_TYPE } from './appTypes';

/**
 * Group conversations by time dimension.
 * Group labels are i18n keys (com_ui_date_*); pass through localize() when rendering.
 * Years use numeric string labels (e.g. "2024").
 */
export function groupConversationsByTime(
  conversations: AppConversation[],
): ConversationGroup[] {
  const now = new Date();
  const todayStart = startOfDay(now);
  const yesterdayStart = startOfDay(addDays(todayStart, -1));
  const past7Start = startOfDay(addDays(todayStart, -6));
  const past30Start = startOfDay(addDays(todayStart, -29));

  const buckets: Record<string, AppConversation[]> = {};
  const yearBuckets: Record<string, AppConversation[]> = {};

  // Sort by updatedAt desc (backend should already do this, but be safe)
  const sorted = [...conversations].sort(
    (a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime(),
  );

  for (const conv of sorted) {
    const d = new Date(conv.updatedAt);

    if (d >= todayStart) {
      (buckets[dateKeys.today] ??= []).push(conv);
    } else if (d >= yesterdayStart) {
      (buckets[dateKeys.yesterday] ??= []).push(conv);
    } else if (d >= past7Start) {
      (buckets[dateKeys.previous7Days] ??= []).push(conv);
    } else if (d >= past30Start) {
      (buckets[dateKeys.previous30Days] ??= []).push(conv);
    } else {
      const year = String(d.getFullYear());
      (yearBuckets[year] ??= []).push(conv);
    }
  }

  const orderedLabels = [
    dateKeys.today,
    dateKeys.yesterday,
    dateKeys.previous7Days,
    dateKeys.previous30Days,
  ];
  const result: ConversationGroup[] = orderedLabels
    .filter((label) => buckets[label]?.length)
    .map((label) => ({ label, conversations: buckets[label] }));

  // Append year groups sorted descending
  Object.keys(yearBuckets)
    .sort((a, b) => Number(b) - Number(a))
    .forEach((year) => {
      result.push({ label: year, conversations: yearBuckets[year] });
    });

  return result;
}

// Match app-proxy's SLUG_PATTERN before treating a value as a single path segment.
function isHostedAppSlug(slug?: string): slug is string {
  return typeof slug === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(slug);
}

export function hasAppShareEntry(app: Pick<AppItem, 'flow_type' | 'app_state' | 'slug'>): boolean {
  if (Number(app.flow_type) === EXTERNAL_APP_FLOW_TYPE) return false;
  return Number(app.flow_type) !== HOSTED_APP_FLOW_TYPE || (app.app_state === 'online' && isHostedAppSlug(app.slug));
}

export function getAppShareUrl(appId: string, flowType: number | string, slug?: string): string {
  if (Number(flowType) === EXTERNAL_APP_FLOW_TYPE) return '';
  if (Number(flowType) === HOSTED_APP_FLOW_TYPE) {
    return isHostedAppSlug(slug) ? `${window.location.origin}/apps/${encodeURIComponent(slug)}/` : '';
  }
  const baseUrl = __APP_ENV__.BASE_URL || '';
  return `${window.location.origin}${baseUrl}/share/app_${appId}_${flowType}`;
}

export function openExternalApp(id: string, mobile: boolean, navigate: (path: string) => void) {
  const path = `/external-apps/${encodeURIComponent(id)}/open`;
  if (mobile) navigate(path);
  else window.open((__APP_ENV__.BASE_URL || '').replace(/\/$/, '') + path, '_blank', 'noopener,noreferrer');
}

// ---- helpers ----

function startOfDay(date: Date): Date {
  const d = new Date(date);
  d.setHours(0, 0, 0, 0);
  return d;
}

function addDays(date: Date, days: number): Date {
  const d = new Date(date);
  d.setDate(d.getDate() + days);
  return d;
}
