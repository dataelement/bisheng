import type { AppItem } from '~/@types/app';
import { recordUsedAppApi } from '~/api/apps';
import { getClientEnvironment } from '~/utils/clientEnvironment';
import { HOSTED_APP_FLOW_TYPE } from './appTypes';

type HostedCard = Pick<AppItem, 'flow_type' | 'app_state' | 'slug'>;

export function isStoppedApp(app: HostedCard) {
  return Number(app.flow_type) === HOSTED_APP_FLOW_TYPE && app.app_state === 'stopped';
}

export function visibleAppCards<T extends HostedCard>(list: T[]): T[] {
  return getClientEnvironment().channel === 'desktop' ? list.filter(app => !isStoppedApp(app)) : list;
}

export function openHostedCard(app: HostedCard & Pick<AppItem, 'id'>) {
  if (isStoppedApp(app) || !app.slug) return;
  // Center and square retain their own tab. Launch in the user gesture before recording use.
  window.open(`/apps/${app.slug}`, '_blank', 'noopener');
  recordUsedAppApi(String(app.id)).catch(() => {});
}
