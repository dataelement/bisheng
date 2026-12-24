import { Skeleton, SkeletonGroup } from '@bisheng/ui';
import { useLocalize } from '~/hooks';

export function ArticleBodySkeleton({ standalone = false }: { standalone?: boolean }) {
  const localize = useLocalize();
  return (
    <SkeletonGroup local={!standalone} label={localize('com_subscription.loading')}
      className="mx-auto flex h-full w-full max-w-[1000px] flex-col gap-4 overflow-hidden px-4 py-6">
      {standalone && <Skeleton width="60%" height={22} />}
      {['70%', '54%', '80%'].map(width => (
        <div key={width} className="flex flex-col gap-3 py-2">
          <Skeleton width="100%" />
          <Skeleton width="94%" />
          <Skeleton width={width} />
        </div>
      ))}
    </SkeletonGroup>
  );
}
