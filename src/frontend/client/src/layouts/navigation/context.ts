import { createContext, useContext } from 'react';
import type { Move, Navigation } from './layout';

type NavigationState = {
  layout: Navigation;
  suspended?: boolean;
  readFailed?: boolean;
  pending?: ReadonlySet<string>;
  markPending?: (plugin: string) => void;
  changes: Move[];
  save: (moves: Move[]) => Promise<void>;
  retryLayout?: () => void;
};
export const NavigationContext = createContext<NavigationState | null>(null);
export const useNavigationState = () => useContext(NavigationContext);

export function canApply(layout: Navigation, plugin: string) {
  return layout.menu_approval_mode_workbench && !layout.web_menu.includes(plugin)
    && (plugin === 'home' || layout.entries.some(e => e.kind === 'builtin' && e.id === plugin && e.access === 'apply'));
}
