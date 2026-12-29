import { atom, selector } from 'recoil';
import type { AppItem } from '~/@types/app';

/** Search query for app center home page */
export const appSearchQueryState = atom<string>({
  key: 'appSearchQueryState',
  default: '',
});

/** Recent apps in server order, including optimistic pin changes. */
export const recentAppsState = atom<AppItem[]>({
  key: 'recentAppsState',
  default: [],
});

/**
 * Filtered apps (search only).
 * Search preserves the order supplied by the app center.
 */
export const filteredAppsSelector = selector<AppItem[]>({
  key: 'filteredAppsSelector',
  get: ({ get }) => {
    const apps = get(recentAppsState);
    const query = get(appSearchQueryState);

    if (!query) return apps; // Preserve backend order

    const q = query.toLowerCase();
    return apps.filter(
      (a) =>
        a.name.toLowerCase().includes(q) ||
        (a.description || '').toLowerCase().includes(q),
    );
  },
});
