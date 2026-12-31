import { Button, Modal } from '@bisheng/ui';
import { GripVertical } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';
import { useNavigationState } from './context';
import { entryKey, moveVisible, type Group } from './layout';
import { AccessBadge } from './AccessBadge';
import { useSidebarEntries } from '../WorkbenchSidebar/useSidebarEntries';

interface Props {
  anchor?: RefObject<HTMLElement>;
  onClose: () => void;
  readFailed: boolean;
  onRetry: () => void;
}

type Placement = { key: string; group: Group; index: number } | 'reset';

export function CustomizeSidebar({ anchor, onClose, readFailed, onRetry }: Props) {
  const t = useLocalize();
  const rows = useSidebarEntries();
  const state = useNavigationState();
  const panel = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const dragging = useRef<string>();
  const [over, setOver] = useState<{ group: Group; gap: number }>();
  const [confirm, setConfirm] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState<Placement>();
  const blocked = pending || readFailed || confirm;
  const finish = () => {
    onClose();
    anchor?.current?.querySelector<HTMLElement>('[data-testid="sidebar-nav-more"]')?.focus({ preventScroll: true });
  };

  useLayoutEffect(() => {
    const nav = anchor?.current;
    const box = panel.current;
    if (!nav || !box) return;
    const place = () => {
      const home = nav.querySelector<HTMLElement>('[data-testid="sidebar-new-chat"]');
      const top = nav.offsetTop + (home ? home.offsetHeight + 8 : 0);
      const height = nav.offsetParent?.clientHeight ?? window.innerHeight;
      const start = Math.max(8, Math.min(top, height - 175));
      box.style.top = start + 'px';
      box.style.maxHeight = Math.max(0, height - start - 10) + 'px';
    };
    place();
    const observer = new ResizeObserver(place);
    observer.observe(nav);
    if (nav.offsetParent) observer.observe(nav.offsetParent);
    const frame = requestAnimationFrame(() => box.querySelector('button')?.focus({ preventScroll: true }));
    return () => { cancelAnimationFrame(frame); observer.disconnect(); };
  }, [anchor]);

  useEffect(() => {
    if (!anchor) return;
    const outside = (event: PointerEvent) => {
      if (!dragging.current && !pending && !panel.current?.contains(event.target as Node)) onClose();
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || dragging.current || pending) return;
      event.preventDefault();
      event.stopPropagation();
      if (confirm) { setConfirm(false); setFailed(undefined); }
      else finish();
    };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', escape, true);
    };
  });

  if (!state) return null;
  const { layout, changes, save } = state;
  const groups = { sidebar: rows.filter(row => row.source?.group === 'sidebar'), more: rows.filter(row => row.source?.group === 'more') };
  const persist = async (edit: Placement) => {
    if (pending || readFailed) return;
    let next: typeof changes = [];
    if (edit !== 'reset') {
      const { key, group, index } = edit;
      const visible = rows.flatMap(row => row.source ? [row.source] : []);
      const placed = moveVisible(layout.entries, visible, changes, key, group, index);
      if (!placed) return;
      next = placed;
    }
    setPending(true);
    setFailed(undefined);
    try {
      await save(next);
      setConfirm(false);
    } catch {
      setFailed(edit);
    } finally {
      setPending(false);
    }
  };
  const clearDrag = () => {
    dragging.current = undefined;
    setOver(undefined);
  };
  const point = (x: number, y: number, drop = false) => {
    const key = dragging.current;
    if (!key || blocked) return;
    const area = list.current?.getBoundingClientRect();
    const hit = document.elementFromPoint(x, y)?.closest<HTMLElement>('[data-placement]');
    if (!area || !hit || !list.current?.contains(hit) || y < area.top || y > area.bottom) {
      setOver(undefined);
      return;
    }
    const rect = hit.getBoundingClientRect();
    const below = y >= rect.top + rect.height / 2;
    const name = hit.dataset.placement;
    const group = name === 'divider' ? (below ? 'more' : 'sidebar') : name;
    if (group !== 'sidebar' && group !== 'more') return;
    const gap = name === 'divider' ? (below ? 0 : groups.sidebar.length)
      : hit.dataset.index === undefined ? 0 : Number(hit.dataset.index) + Number(below);
    if (!drop) {
      setOver({ group, gap });
      return;
    }
    const source = groups[group].findIndex(row => row.source && entryKey(row.source) === key);
    const index = source >= 0 && source < gap ? gap - 1 : gap;
    if (index !== source) void persist({ key, group, index });
  };
  const renderGroup = (group: Group) => {
    const items = groups[group];
    const title = t(group === 'sidebar' ? 'com_workbench_sidebar.sidebar' : 'com_workbench_sidebar.more');
    const gap = over?.group === group ? over.gap : -1;
    return <div role="group" aria-label={title}>
      {!items.length && <div data-placement={group} className={cn(
        'mx-1 rounded-lg border border-dashed px-1 py-2 text-center text-caption',
        gap === 0 ? 'border-blue-500 text-blue-500' : 'border-border-base text-text-2')}>
        {t('com_workbench_sidebar.drop', { group: title })}
      </div>}
      {items.map((item, index) => {
        const source = item.source;
        if (!source) return null;
        const key = entryKey(source);
        return <button type="button" key={key} draggable={!blocked} disabled={confirm || readFailed}
          aria-disabled={blocked} title={item.label} data-entry={key} data-placement={group}
          data-index={index} aria-keyshortcuts="ArrowUp ArrowDown"
          onDragStart={event => {
            dragging.current = key;
            event.dataTransfer.setData('text/plain', key);
            event.dataTransfer.effectAllowed = 'move';
          }}
          onDragEnd={clearDrag}
          onKeyDown={event => {
            if (dragging.current || blocked || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
            event.preventDefault();
            const to = index + (event.key === 'ArrowUp' ? -1 : 1);
            if (to >= 0 && to < items.length) void persist({ key, group, index: to });
            else if (to < 0 && group === 'more') void persist({ key, group: 'sidebar', index: groups.sidebar.length });
            else if (to >= items.length && group === 'sidebar') void persist({ key, group: 'more', index: 0 });
            requestAnimationFrame(() => Array.from(list.current?.querySelectorAll<HTMLElement>('[data-entry]') ?? [])
              .find(el => el.dataset.entry === key)?.focus());
          }}
          className={cn('flex h-8 w-full cursor-grab select-none items-center gap-2 rounded-lg px-1.5 text-left text-body text-text-1 hover:bg-fill-1 focus-visible:outline-blue-500 active:cursor-grabbing',
            gap === index && 'shadow-[inset_0_2px_currentColor] text-blue-500',
            gap === items.length && index === items.length - 1 && 'shadow-[inset_0_-2px_currentColor] text-blue-500')}>
          <span className="pointer-events-none flex size-4 shrink-0 items-center justify-center text-[16px] [&>svg]:size-full">{item.icon}</span>
          <span className="min-w-0 flex-1 truncate">{item.label}</span>
          {source.access === 'apply' && <AccessBadge plugin={source.id} />}
          <span className="-mr-1.5 flex h-full w-6 touch-none items-center justify-center"
            onPointerDown={event => {
              if (blocked || event.pointerType === 'mouse' || !event.isPrimary) return;
              event.currentTarget.setPointerCapture(event.pointerId);
              dragging.current = key;
            }}
            onPointerMove={event => {
              if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
              const area = list.current?.getBoundingClientRect();
              if (area && list.current) {
                if (event.clientY < area.top + 18) list.current.scrollTop -= 8;
                if (event.clientY > area.bottom - 18) list.current.scrollTop += 8;
              }
              point(event.clientX, event.clientY);
            }}
            onPointerUp={event => {
              if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
              point(event.clientX, event.clientY, true);
              clearDrag();
            }}
            onPointerCancel={clearDrag}>
            <GripVertical aria-hidden className="size-3.5 text-text-3" />
          </span>
        </button>;
      })}
    </div>;
  };
  const title = t(confirm ? 'com_workbench_sidebar.resetTitle' : 'com_workbench_sidebar.customize');
  const done = !confirm && <Button size="small" variant="text" disabled={pending} onClick={finish}>{t('com_workbench_sidebar.done')}</Button>;
  const body = <>
    {readFailed && <div role="alert" className="px-2 text-caption">{t('com_workbench_sidebar.readFailed')}
      <Button size="small" variant="text" onClick={onRetry}>{t('com_ui_retry')}</Button></div>}
    <div ref={list} className="min-h-0 overflow-y-auto overscroll-contain"
      onDragOver={event => {
        if (!dragging.current || blocked) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        point(event.clientX, event.clientY);
      }}
      onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(undefined); }}
      onDrop={event => {
        event.preventDefault();
        point(event.clientX, event.clientY, true);
        clearDrag();
      }}>
      {confirm ? <p role="status" className="px-1.5 py-2 text-body-sm text-text-2">
        {t('com_workbench_sidebar.resetConfirm')}
      </p> : rows.length ? <>
        {renderGroup('sidebar')}
        <div role="separator" data-placement="divider" aria-label={t('com_workbench_sidebar.more')}
          className="flex h-8 items-center gap-2 px-1.5 text-caption text-text-2">
          {t('com_workbench_sidebar.more')}<span className="h-px flex-1 bg-border-base" />
        </div>
        {renderGroup('more')}
      </> : <div className="p-2 text-caption text-text-2">{t('com_workbench_sidebar.noEntries')}</div>}
    </div>
    {failed && <div role="alert" className="px-1.5 text-caption text-text-2">{t('com_workbench_sidebar.saveFailed')}
      <Button size="small" variant="text" onClick={() => void persist(failed)}>{t('com_ui_retry')}</Button></div>}
  </>;
  const reset = <div className="flex flex-wrap items-center justify-between">
    {confirm && <Button size="small" variant="text" color="default" disabled={pending}
      onClick={() => { setConfirm(false); setFailed(undefined); }}>{t('com_ui_cancel')}</Button>}
    <Button size="small" variant="text" color={confirm ? 'primary' : 'default'} disabled={pending || readFailed}
      onClick={() => { if (confirm) void persist('reset'); else { setFailed(undefined); setConfirm(true); } }}>
      {t(confirm ? 'com_workbench_sidebar.resetAction' : 'com_workbench_sidebar.reset')}
    </Button>
  </div>;
  // Earlier desktop shells have no web sidebar anchor and still open the workspace dialog.
  if (!anchor) return <Modal open size="medium" title={title} submitting={pending}
    onOpenChange={open => { if (!open && !pending) onClose(); }} footer={<>{reset}{done}</>}>{body}</Modal>;
  return <div ref={panel} role="dialog" aria-label={title} aria-busy={pending} data-testid="sidebar-editor"
    className="absolute inset-x-2 z-30 flex flex-col rounded-[14px] border border-border-base bg-white px-1.5 py-1 shadow-lg">
    <div className="flex h-8 shrink-0 items-center justify-between pl-1.5 text-body-sm text-text-2">{title}{done}</div>
    {body}
    <div className="mt-1 shrink-0 border-t border-border-base pt-1">{reset}</div>
  </div>;
}
