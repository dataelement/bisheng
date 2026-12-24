import { Skeleton } from '@bisheng/ui';

export function ArticleSkeletons({ grid = false }: { grid?: boolean }) {
  return (
    <div className={grid ? 'grid grid-cols-2 gap-x-8' : undefined}>
      {Array.from({ length: grid ? 6 : 5 }, (_, index) => (
        <div key={index} className="flex h-[100px] gap-6 py-3 min-[768px]:h-[120px] min-[768px]:py-4">
          <div className="flex min-w-0 flex-1 flex-col gap-3 py-1">
            <Skeleton width="72%" height={16} />
            <Skeleton width="92%" />
            <div className="mt-auto"><Skeleton width="38%" height={10} /></div>
          </div>
          <div className="size-16 shrink-0 self-end min-[768px]:size-[88px]">
            <Skeleton width="100%" height="100%" />
          </div>
        </div>
      ))}
    </div>
  );
}
