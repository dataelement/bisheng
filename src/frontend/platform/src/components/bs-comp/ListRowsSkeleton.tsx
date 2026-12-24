import { Skeleton, SkeletonGroup } from '@bisheng/ui';
import { useTranslation } from 'react-i18next';

export function ListRowsSkeleton({ avatar = false }: { avatar?: boolean }) {
    const { t } = useTranslation('bs');
    return (
        <SkeletonGroup local label={t('bench.loading')} className="w-full">
            {['64%', '42%', '56%'].map(width => (
                <div key={width} className={avatar ? 'flex h-[58px] items-center gap-4' : 'flex h-8 items-center gap-2 px-2'}>
                    {avatar && <Skeleton width={32} height={32} radius="50%" />}
                    <Skeleton width={width} />
                </div>
            ))}
        </SkeletonGroup>
    );
}
