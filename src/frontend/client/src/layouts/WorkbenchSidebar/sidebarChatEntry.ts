import { PROCUREMENT_PATH } from '~/components/zhgyl/procurementPath';
import { advisorScene } from '~/components/zhgyl/scenes';
import { isProcurementAppChat } from '~/pages/appChat/appChatOrigin';

export type SidebarChatEntry = 'home' | 'zhgyl-procurement' | 'zhgyl-forecast' | 'zhgyl-orders';

/** Query-selected modules share /c/new, so pathname matching alone cannot select a row. */
export function sidebarChatEntry(pathname: string, search: string): SidebarChatEntry | null {
  if (pathname === PROCUREMENT_PATH || pathname === PROCUREMENT_PATH + '/' || isProcurementAppChat(pathname, search)) return 'zhgyl-procurement';
  if (!/^\/(c|linsight)(\/|$)/.test(pathname)) return null;
  const params = new URLSearchParams(search);
  if (/^\/c\/new\/?$/.test(pathname)) {
    const module = params.get('module');
    if (module === 'procurement-forecast') return 'zhgyl-forecast';
    if (module === 'order-tracking') return 'zhgyl-orders';
    if (module) return null;
  }
  if (/^\/c\/[^/]+\/?$/.test(pathname)) {
    const scene = advisorScene(search);
    if (scene === 'orders') return 'zhgyl-orders';
    if (scene) return 'zhgyl-procurement';
  }
  return 'home';
}
