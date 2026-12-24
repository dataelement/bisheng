import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { useTranslation } from "react-i18next";

export function SpaceDirectoryLoading({ card }: { card: boolean }) {
  const { t } = useTranslation("knowledge");
  return (
    <SkeletonGroup label={t("f118.loading_directory")} className="contents">
      {Array.from({ length: 6 }, (_, index) => card ? (
        <div key={index} className="flex h-[160px] min-w-0 flex-col gap-3 rounded-md border border-border-base p-2">
          <Skeleton width="100%" height={96} />
          <Skeleton width="70%" />
          <Skeleton width="36%" height={10} />
        </div>
      ) : (
        <div key={index} className="flex h-14 items-center gap-2 px-4">
          <Skeleton width={32} height={32} />
          <div className="flex flex-1 flex-col gap-2">
            <Skeleton width="46%" />
            <Skeleton width="24%" height={10} />
          </div>
        </div>
      ))}
    </SkeletonGroup>
  );
}
