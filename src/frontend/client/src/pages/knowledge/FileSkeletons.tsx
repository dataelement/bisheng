import { Skeleton } from '@bisheng/ui';

export function FileSkeletons({ columns }: { columns?: number }) {
  return Array.from({ length: columns ? columns * 2 : 6 }, (_, index) =>
    columns ? (
      <div key={index} className="flex h-40 min-w-0 flex-col gap-3 rounded-lg border border-border-base p-2">
        <Skeleton width="100%" height={96} />
        <Skeleton width="70%" />
        <Skeleton width="36%" height={10} />
      </div>
    ) : (
      <div key={index} className="flex h-14 items-center gap-3 px-4 touch-mobile:h-[72px]">
        <div className="size-8 touch-mobile:size-12"><Skeleton width="100%" height="100%" /></div>
        <div className="flex flex-1 flex-col gap-2">
          <Skeleton width="46%" />
          <Skeleton width="24%" height={10} />
        </div>
      </div>
    ),
  );
}
