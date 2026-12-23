import { createContext, useContext, type ReactNode } from 'react';
import { useSkeletonVisible } from '../../hooks/pageLoading';
import { Skeleton } from '../Skeleton';
import styles from './TreeNavigation.module.css';

interface TreeNavigationLoadingScopeProps {
  children: ReactNode;
  label: string;
  /** Keep one deadline across root loading and automatic expansion. */
  initialLoading?: boolean;
  immediate?: boolean;
  page?: boolean;
}

const LoadingContext = createContext<{ label?: string; visible?: boolean }>({});

export function TreeNavigationLoadingScope({ children, label, initialLoading = false, immediate = false, page }: TreeNavigationLoadingScopeProps) {
  const visible = useSkeletonVisible(initialLoading && !immediate, !page);
  return (
    <LoadingContext.Provider value={{ label, visible: initialLoading ? immediate || visible : undefined }}>
      {children}
    </LoadingContext.Provider>
  );
}

interface TreeNavigationLoadingProps {
  as?: 'li' | 'div';
  depth?: number;
  label?: string;
  expandedRoot?: boolean;
}

/** For lazy subtrees that own their query, or pickers with a custom row layout. */
export function TreeNavigationLoading({ as: Tag = 'li', label, depth = 0, expandedRoot }: TreeNavigationLoadingProps) {
  const scope = useContext(LoadingContext);
  const show = useSkeletonVisible(true, true, scope.visible);
  if (!show) return null;
  const widths = depth ? ['58%', '42%'] : ['62%', '58%', '42%'];
  return (
    <Tag role="status" aria-label={label ?? scope.label} className={styles.loading}>
      {widths.map((width, index) => (
        <div key={width} aria-hidden="true" className={styles.loadingRow}
          style={{ paddingInlineStart: `calc(${depth + (expandedRoot && index ? 1 : 0)} * var(--tree-indent, 1.25rem))` }}>
          <span className={styles.loadingSlot}><Skeleton width={8} height={8} radius={2} /></span>
          <span className={styles.loadingSlot}><Skeleton width={14} height={14} radius={3} /></span>
          <div className={styles.loadingName}><Skeleton width={width} height={10} /></div>
        </div>
      ))}
    </Tag>
  );
}
