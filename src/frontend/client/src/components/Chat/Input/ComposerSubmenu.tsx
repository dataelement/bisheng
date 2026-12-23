import { createContext, useContext, useId, useLayoutEffect, useRef, type KeyboardEvent, type ReactNode } from 'react';
import { DropdownMenuItem } from '~/components/ui';

export const ComposerMenuContext = createContext<{
  page: string | null;
  setPage: (page: string | null) => void;
}>({ page: null, setPage: () => {} });

/** A clicked category opens its own page within the composer-anchored menu. */
export function ComposerSubmenu({ label, icon, description, disabled, pageId, children }: {
  label: string; icon: ReactNode; description?: string; disabled?: boolean; children: ReactNode;
  /** Fixed name, for a control outside the menu that opens this page directly. */
  pageId?: string;
}) {
  const { page, setPage } = useContext(ComposerMenuContext);
  const ownId = useId();
  const id = pageId ?? ownId;
  const active = page === id;
  const panel = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (active) panel.current?.querySelector<HTMLInputElement>('[data-composer-picker-search]')?.focus();
  }, [active]);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const search = panel.current?.querySelector<HTMLInputElement>('[data-composer-picker-search]');
    if (!search || event.key === 'Escape') return;
    const firstItem = panel.current?.querySelector<HTMLElement>('[role^="menuitem"]:not([data-disabled])');
    if (event.target === search) {
      // Keep typing and IME input out of Radix's menu typeahead.
      event.stopPropagation();
      if (event.nativeEvent.isComposing) return;
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        firstItem?.focus();
      } else if (event.key === 'Enter') {
        event.preventDefault();
        firstItem?.click();
      }
    } else if (event.key === 'ArrowUp' && event.target === firstItem) {
      event.preventDefault();
      search.focus();
    }
  };

  if (page && !active) return null;
  if (active) return <div ref={panel} className="dsh-command-submenu" onKeyDownCapture={handleKeyDown}>
    {children}
  </div>;
  return <DropdownMenuItem disabled={disabled} aria-label={description ? label : undefined} aria-haspopup="menu" className="gap-2"
    onSelect={(event) => { event.preventDefault(); setPage(id); }}>
    {icon}<span className="dsh-command-name">{label}</span>
    {description && <span className="dsh-command-description">{description}</span>}
  </DropdownMenuItem>;
}
