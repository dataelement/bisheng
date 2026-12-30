import { Skeleton, SkeletonGroup } from '@bisheng/ui';
import { createContext, useContext, useLayoutEffect } from 'react';
import { useLocalize } from '~/hooks';
import { appCardSurfaceClassName } from '~/pages/apps/components/appCardStyles';
import { MODULE_SQUARE_GRID } from './index';

interface ModuleCardSkeletonsProps {
  kind: 'app' | 'space' | 'channel' | 'skill';
  /** Home pages supply their own 300px grid. Square cards start at 276px. */
  grid?: string;
}

// The lazy placeholder and the first empty grid share a timer in the unified square.
// Standalone module pages still use the normal route-aware SkeletonGroup.
export const SquareCardLoadingContext = createContext<{
  visible: boolean;
  setPending: (pending: boolean) => void;
} | null>(null);

export function ModuleCardSkeletons({ kind, grid }: ModuleCardSkeletonsProps) {
  const localize = useLocalize();
  const scope = useContext(SquareCardLoadingContext);
  const setPending = scope?.setPending;
  useLayoutEffect(() => {
    if (!setPending) return;
    setPending(true);
    return () => setPending(false);
  }, [setPending]);

  if (scope && !scope.visible) return null;
  const label = localize('com_list_loading');
  const className = 'pointer-events-none w-full [container-type:inline-size]';
  const cards = <CardGrid kind={kind} grid={grid} />;
  return scope ? (
    <div role="status" aria-label={label} className={className}>{cards}</div>
  ) : (
    <SkeletonGroup label={label} className={className}>{cards}</SkeletonGroup>
  );
}

function CardGrid({ kind, grid }: ModuleCardSkeletonsProps) {
  const count = grid
    ? '[@container(width<624px)]:[&>:nth-child(n+4)]:hidden [@container(624px<=width<948px)]:[&>:nth-child(n+5)]:hidden'
    : '[@container(width<576px)]:[&>:nth-child(n+4)]:hidden [@container(576px<=width<876px)]:[&>:nth-child(n+5)]:hidden';
  const icon = { app: 38, space: 36, skill: 32, channel: 0 }[kind];
  const surface = {
    app: appCardSurfaceClassName + ' h-[140px]',
    space: 'rounded-3xl bg-fill-1 p-4 min-h-[140px]',
    channel: 'channel-card rounded-2xl bg-fill-1 p-4 min-h-[140px]',
    skill: 'rounded-lg border border-border-base p-4 min-h-32',
  }[kind];

  return (
    <div className={`${grid ?? MODULE_SQUARE_GRID} ${count}`}>
      {Array.from({ length: 6 }, (_, index) => (
        <div key={index} className={`flex min-w-0 flex-col ${surface}`}>
          <div className="flex min-h-6 items-center gap-2">
            {icon > 0 && <Skeleton width={icon} height={icon} radius={12} />}
            <div className="flex-1"><Skeleton width="60%" height={14} /></div>
          </div>
          <div className="mt-2 flex h-[22px] items-center"><Skeleton width="80%" /></div>
          {(kind === 'skill' || kind === 'channel') && <Skeleton width="55%" />}
          {kind !== 'skill' && (
            <div className="mt-auto flex h-6 items-center justify-between">
              <Skeleton width={64} height={10} />
              <Skeleton width={64} height={10} />
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
