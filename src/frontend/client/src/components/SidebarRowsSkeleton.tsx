import { Skeleton, SkeletonGroup } from '@bisheng/ui';
import { useLocalize } from '~/hooks';

export function SidebarRowsSkeleton() {
  const localize = useLocalize();
  return (
    <SkeletonGroup local label={localize('com_list_loading')} className="px-2">
      {['72%', '52%', '64%'].map((width) => (
        <div key={width} className="flex h-8 items-center coarse-pointer:h-11">
          <Skeleton width={width} />
        </div>
      ))}
    </SkeletonGroup>
  );
}
