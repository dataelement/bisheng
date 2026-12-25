import { Button } from "@bisheng/ui";
import { SidebarRowsSkeleton } from "~/components/SidebarRowsSkeleton";
import { useEffect, useRef, type ReactNode } from "react";
import type { KnowledgeSpace, SpaceSortType } from "~/api/knowledge";
import { useLocalize } from "~/hooks";
import { cn } from "~/utils";
import { SectionHeader } from "./SectionHeader";

type SpaceSectionType = "department" | "created" | "joined";

export type KnowledgeSpaceSection = {
    type: SpaceSectionType;
    title: string;
    spaces: KnowledgeSpace[];
    loadMore?: () => void;
    loading?: boolean;
    collapsed: boolean;
    onToggle: () => void;
    sortValue: SpaceSortType;
};

interface KnowledgeSpaceSectionsProps {
    sections: KnowledgeSpaceSection[];
    sortOptions: { value: SpaceSortType; label: string }[];
    onSortChange: (type: SpaceSectionType, value: SpaceSortType) => void;
    renderSpaceItem: (space: KnowledgeSpace, type: SpaceSectionType) => ReactNode;
    onCreateSpace: () => void;
    onKnowledgeSquare?: () => void;
    mode: "drawer" | "page";
}

function SpaceListEnd({ loadMore }: { loadMore: () => void }) {
    const ref = useRef<HTMLDivElement>(null);
    const localize = useLocalize();
    useEffect(() => {
        if (!ref.current || typeof IntersectionObserver === "undefined") return;
        const observer = new IntersectionObserver(([entry]) => {
            if (entry.isIntersecting) loadMore();
        }, { rootMargin: "0px 0px 300px" });
        observer.observe(ref.current);
        return () => observer.disconnect();
    }, [loadMore]);
    return (
        <div ref={ref}>
            <Button variant="text" onClick={() => loadMore()}>{localize("com_permission.load_more")}</Button>
        </div>
    );
}

export function KnowledgeSpaceSections({
    sections,
    sortOptions,
    onSortChange,
    renderSpaceItem,
    onCreateSpace,
    onKnowledgeSquare,
    mode,
}: KnowledgeSpaceSectionsProps) {
    const localize = useLocalize();
    const sortFieldLabel = localize("com_knowledge.sort_field");
    // Keep empty content aligned to the visible tree viewport during horizontal scroll.
    const pinnedEmptyClassName = "sticky left-0 -mx-3 w-[100cqi]";

    const compact = mode === "drawer";
    const renderEmptyState = (stretch: boolean) => (
        <div className={cn(
            "flex items-center justify-center text-center text-body text-text-3",
            compact && pinnedEmptyClassName,
            compact ? "py-6" : stretch ? "flex-1 py-6" : "h-24",
        )}>
            {localize("com_knowledge.no_data")}
        </div>
    );

    return (
        <>
            {sections.map((section) => {
                const stretch = !compact && section.type === "joined" && !section.collapsed;
                return (
                    <div key={section.type} className={cn("pb-4", stretch && "flex flex-1 flex-col")}>
                        <SectionHeader
                            title={section.title}
                            collapsed={section.collapsed}
                            onToggle={section.onToggle}
                            sortValue={section.sortValue}
                            sortOptions={sortOptions}
                            sortFieldLabel={sortFieldLabel}
                            onSortChange={(value) => onSortChange(section.type, value as SpaceSortType)}
                            onAdd={section.type === "created" ? onCreateSpace : undefined}
                            addLabel={localize("com_knowledge.create")}
                            onSquare={compact && section.type === "joined" ? onKnowledgeSquare : undefined}
                            squareLabel={localize("com_knowledge.go_to_square")}
                            compact={compact}
                        />
                        {!section.collapsed && (
                            <div className={cn(
                                compact ? "space-y-1 px-3" : "w-[100cqi] px-4 py-2",
                                stretch && "flex flex-1 flex-col",
                            )}>
                                {section.spaces.map((space) => renderSpaceItem(space, section.type))}
                                {section.loadMore && <SpaceListEnd loadMore={section.loadMore} />}
                                {!section.spaces.length && section.loading && <SidebarRowsSkeleton />}
                                {!section.spaces.length && !section.loading && renderEmptyState(stretch)}
                            </div>
                        )}
                    </div>
                );
            })}
        </>
    );
}
