import { useSkeletonVisible } from '../../hooks/pageLoading';
import type { CSSProperties, ReactNode } from 'react';
import styles from './Skeleton.module.css';

export interface SkeletonProps {
  width?: CSSProperties['width'];
  height?: CSSProperties['height'];
  radius?: CSSProperties['borderRadius'];
}

/** One decorative block. Its host owns the layout and announces loading once. */
export function Skeleton({ width, height, radius }: SkeletonProps) {
  return (
    <span
      aria-hidden="true"
      className={styles.block}
      data-slot="skeleton"
      style={{ width, height, borderRadius: radius }}
    />
  );
}

interface SkeletonGroupProps {
  label: string;
  children: ReactNode;
  className?: string;
  /** Sidebars and dialogs load independently of the page route. */
  local?: boolean;
}

/** Mount only while the first result is pending. One timer and one status per region. */
export function SkeletonGroup({ label, children, className, local }: SkeletonGroupProps) {
  const visible = useSkeletonVisible(true, local);
  if (!visible) return null;
  return (
    <>
      <span role="status" className="sr-only">{label}</span>
      <div aria-hidden="true" className={className}>{children}</div>
    </>
  );
}
