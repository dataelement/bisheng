import { Outlined } from 'bisheng-icons';
import { Children, forwardRef, useId, useRef, type ComponentProps, type ComponentPropsWithoutRef, type CSSProperties, type ReactNode } from 'react';
import cn from '../../utils/cn';
import { useLoadingIndicatorRenderer } from '../../providers/LoadingIndicatorProvider';
import { Dropdown } from '../Dropdown';
import styles from './TreeNavigation.module.css';
import { TreeNavigationLoading } from './TreeNavigationLoading';
import { useTreeViewport } from './useTreeViewport';

export interface TreeNavigationProps extends Omit<ComponentProps<'nav'>, 'aria-label'> {
  'aria-label': string;
  size?: 'small' | 'medium';
  /** Draw vertical guides alongside expanded branches. */
  showLine?: boolean;
  /** Stable value changed by the caller to reveal the same current node again. */
  revealKey?: string | number;
}

export function TreeNavigation({ children, className, size = 'small', showLine = false, revealKey, ...props }: TreeNavigationProps) {
  const viewportRef = useRef<HTMLElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  useTreeViewport(viewportRef, contentRef, revealKey);

  return (
    <nav {...props} ref={viewportRef} tabIndex={0} className={cn(styles.viewport, className)} data-size={size} data-show-line={showLine}>
      <div ref={contentRef} className={styles.content}>{children}</div>
    </nav>
  );
}

export interface TreeNavigationListProps extends ComponentProps<'ul'> {
  loading?: boolean;
  loadingLabel?: string;
  expandedRoot?: boolean;
  depth?: number;
}

export function TreeNavigationList({
  className, children, loading, loadingLabel, expandedRoot, depth, ...props
}: TreeNavigationListProps) {
  const pending = loading && !props.hidden && Children.toArray(children).length === 0;
  return (
    <ul {...props} className={cn(styles.list, className)}>
      {pending ? <TreeNavigationLoading label={loadingLabel} depth={depth} expandedRoot={expandedRoot} /> : children}
    </ul>
  );
}

export interface TreeNavigationGroupProps {
  label: string;
  expanded: boolean;
  onToggle: (button: HTMLButtonElement, bottomPinned: boolean) => void;
  pin?: 'first' | 'middle' | 'last';
  actions?: ReactNode;
  children: ReactNode;
}

export function TreeNavigationGroup({ label, expanded, onToggle, pin, actions, children }: TreeNavigationGroupProps) {
  const id = useId();
  const anchor = useRef<HTMLDivElement>(null);
  function toggle(button: HTMLButtonElement) {
    const header = button.parentElement;
    const bottomPinned = !!(pin && pin !== 'first' && header && anchor.current &&
      anchor.current.getBoundingClientRect().top > header.getBoundingClientRect().top + 0.5);
    onToggle(button, bottomPinned);
  }
  return (
    <section className={styles.group} aria-labelledby={`${id}-label`} data-tree-group="" data-tree-pin={pin}>
      {pin && <div ref={anchor} data-tree-anchor="" aria-hidden="true" />}
      <div className={styles.groupHeader} data-tree-group-header="">
        <button type="button" className={styles.groupToggle} aria-expanded={expanded} aria-controls={id} data-tree-group-toggle="" onClick={(event) => toggle(event.currentTarget)}>
          <span id={`${id}-label`} className="truncate" title={label}>{label}</span>
          {expanded ? <Outlined.Down aria-hidden /> : <Outlined.Right aria-hidden />}
        </button>
        {actions}
      </div>
      <div id={id} className={styles.groupBody} hidden={!expanded}>{expanded && children}</div>
    </section>
  );
}

export interface TreeNavigationGroupActionProps extends Omit<ComponentPropsWithoutRef<'button'>, 'aria-label' | 'type'> {
  'aria-label': string;
}

export const TreeNavigationGroupAction = forwardRef<HTMLButtonElement, TreeNavigationGroupActionProps>(
  function TreeNavigationGroupAction({ className, ...props }, ref) {
    return <button {...props} ref={ref} type="button" className={cn(styles.groupAction, className)} />;
  },
);

/** Keep the indentation slot, but never expose a toggle for a known leaf. */
export function TreeNavigationDisclosure({ hasChildren, ...props }: ComponentPropsWithoutRef<'button'> & {
  hasChildren?: boolean | null;
}) {
  return hasChildren === false
    ? <span className={props.className} aria-hidden />
    : <button type="button" {...props} />;
}

export interface TreeNavigationNodeProps {
  /** Missing/null means unknown: preserve lazy expansion for older APIs. */
  hasChildren?: boolean | null;
  name: string;
  depth?: number;
  icon: ReactNode;
  /** Display-only content adjacent to the name. */
  marker?: ReactNode;
  current?: boolean | 'page' | 'location';
  disabled?: boolean;
  href?: string;
  onSelect?: () => void;
  disclosure?: { expanded: boolean; label: string; onToggle: () => void };
  hideLeafArrow?: boolean;
  actions?: ReactNode;
  loading?: boolean;
  loadingLabel?: string;
  /** Child list items, including any branch error or pagination state. */
  children?: ReactNode;
  /** `data-testid` of the row's select target. */
  testId?: string;
}

export function TreeNavigationNode({
  name, depth = 0, icon, marker, current, disabled, href, onSelect, disclosure, hasChildren, hideLeafArrow, actions, children, testId,
  loading, loadingLabel,
}: TreeNavigationNodeProps) {
  const id = useId();
  const expanded = disclosure?.expanded ?? true;
  const targetProps = {
    'aria-current': current || undefined,
    'data-tree-target': '',
    'data-testid': testId,
    className: styles.target,
    onClick: onSelect,
    title: name,
  };
  const targetContent = (
    <>
      <span className={styles.iconSlot} aria-hidden>{icon}</span>
      <span className={styles.nameSlot}>
        {/* The hidden copy gives the row the width needed to scroll to the end of the name. */}
        <span className={styles.intrinsicName} aria-hidden="true"><span>{name}</span>{marker}</span>
        <span className={styles.visibleName} data-tree-name=""><span>{name}</span>{marker}</span>
      </span>
    </>
  );

  return (
    <li data-tree-node="" style={{ '--tree-depth': depth } as CSSProperties}>
      <div
        className={styles.row}
        data-tree-row=""
        data-current={Boolean(current)}
        data-actions={actions ? '' : undefined}
      >
        {disclosure ? (
          <TreeNavigationDisclosure hasChildren={hasChildren} className={styles.disclosure} data-tree-disclosure="" aria-label={disclosure.label}
            aria-expanded={expanded} aria-controls={id} onClick={disclosure.onToggle}>
            {expanded ? <Outlined.Down aria-hidden /> : <Outlined.Right aria-hidden />}
          </TreeNavigationDisclosure>
        ) : <span className={styles.disclosure} aria-hidden>{hasChildren !== false && !hideLeafArrow && <Outlined.Right />}</span>}
        {href && !disabled
          ? <a {...targetProps} href={href}>{targetContent}</a>
          : <button {...targetProps} type="button" disabled={disabled}>{targetContent}</button>}
        {actions && <div className={styles.rowActions}>{actions}</div>}
      </div>
      {hasChildren !== false && (disclosure || children || loading) && (
        <TreeNavigationList id={id} hidden={!expanded || (!children && !loading)}
          loading={loading} loadingLabel={loadingLabel} depth={depth + 1}>
          {expanded && children}
        </TreeNavigationList>
      )}
    </li>
  );
}

export interface TreeNavigationMenuProps extends Pick<ComponentProps<typeof Dropdown>, 'menu' | 'onOpenChange' | 'onCloseAutoFocus' | 'disabled'> {
  label: string;
}

export function TreeNavigationMenu({ label, ...props }: TreeNavigationMenuProps) {
  return (
    <Dropdown {...props} align="end">
      <button type="button" className={styles.menuTrigger} aria-label={label} data-tree-menu="">
        <Outlined.More aria-hidden />
      </button>
    </Dropdown>
  );
}

export interface TreeNavigationStatusProps {
  children: ReactNode;
  depth?: number;
  loading?: boolean;
}

export function TreeNavigationStatus({ children, depth = 0, loading }: TreeNavigationStatusProps) {
  const renderIndicator = useLoadingIndicatorRenderer();
  return (
    <li className={styles.status} style={{ '--tree-depth': depth } as CSSProperties}>
      {loading ? <span role="status" className="flex items-center gap-1">
        {renderIndicator ? <>
          <span className="inline-flex shrink-0" aria-hidden>{renderIndicator({ className: 'size-4' })}</span>
          <span className="sr-only">{children}</span>
        </> : <>
          <Outlined.Loading aria-hidden className="size-4 shrink-0 animate-spin motion-reduce:animate-none" />
          {children}
        </>}
      </span> : children}
    </li>
  );
}
