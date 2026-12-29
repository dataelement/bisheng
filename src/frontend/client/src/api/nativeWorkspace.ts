import { nativeApiPath as apiPath, nativeStreamTarget } from '@bisheng/api-client';

type WorkspaceWindow = Window & { BishengNativeAuth?: { workspacePath?: string } };

// Read once: in-page navigation may remove the host's initial query marker.
function readWorkspacePath(): string | undefined {
  if (typeof window === 'undefined' || window.top !== window || location.protocol !== 'https:' ||
      new URLSearchParams(location.search).get('bsNativeCookie') !== '1') return;
  const path = (window as WorkspaceWindow).BishengNativeAuth?.workspacePath ?? '/workspace';
  if (typeof path !== 'string' || !path.startsWith('/') || !path.endsWith('/workspace') ||
      /\/\/|\\|%(?:2f|5c|2e|00|25)/i.test(path)) return;
  if (location.pathname === path || location.pathname.startsWith(path + '/')) return path;
}

export const nativeWorkspacePath = readWorkspacePath();
export const nativePrefix = nativeWorkspacePath?.slice(0, -'/workspace'.length) ?? '';

export const nativeApiPath = (raw: string) => apiPath(raw, nativeWorkspacePath);
export const streamTarget = (raw: string) => nativeStreamTarget(raw, nativeWorkspacePath);

export function prepareNativeUrl(config: { url?: string; baseURL?: string }): void {
  if (config.baseURL && new URL(config.baseURL, location.origin).origin !== location.origin) return;
  const api = nativeApiPath(config.url ?? '');
  if (api) {
    config.url = api;
    config.baseURL = nativeWorkspacePath;
  }
}
