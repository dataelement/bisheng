import { KnowledgeDeletionDialog } from "../SpaceDetail/KnowledgeDeletionDialog";
import { ApiRequestFailure } from "~/components/ApiRequestFailure";
import { KNOWLEDGE_SPACE_FILES_REFRESH_EVENT, type KnowledgeSpaceFilesRefreshEventDetail } from "../hooks/useFileManager";
import { useKnowledgeSpaceLists, type SpaceListCache } from "../hooks/useKnowledgeSpaceLists";
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { KnowledgeSpace, SpaceSortType } from "~/api/knowledge";
import KnowledgeSpaceItem from "./KnowledgeSpaceItem";
import KnowledgeSpaceCardItem from "./KnowledgeSpaceCardItem";
import { KnowledgeSpaceSections, type KnowledgeSpaceSection } from "./KnowledgeSpaceSections";
import { useSpaceActions } from "../hooks/useSpaceActions";
import { useLocalize } from "~/hooks";
import { cn } from "~/utils";
import { hasKnowledgeSpaceAction, useKnowledgeSpaceActions } from "../hooks/useKnowledgeSpacePermissions";
import { useDynamicEllipsis } from "../hooks/useDynamicEllipsis";

interface KnowledgeSpaceSidebarProps {
  /** `drawer`: compact space switcher under the file-page title (rows only select).
   *  `page`: mobile full-page list with card rows and their action menus. */
  mode: "drawer" | "page";
  activeSpaceId?: string;
  onSpaceSelect: (space: KnowledgeSpace | null) => void;
  /** Pin of the active space: update it in place, never re-select it
   *  (re-selecting navigates to the space root and drops the open folder). */
  onActiveSpaceUpdate: (space: KnowledgeSpace) => void;
  onCreateSpace: () => void;
  onSpaceSettings: (space: KnowledgeSpace) => void;
  onKnowledgeSquare?: () => void;
}

export function KnowledgeSpaceSidebar({
  mode,
  activeSpaceId,
  onSpaceSelect,
  onActiveSpaceUpdate,
  onCreateSpace,
  onSpaceSettings,
  onKnowledgeSquare,
}: KnowledgeSpaceSidebarProps) {
  const localize = useLocalize();
  const [createdCollapsed, setCreatedCollapsed] = useState(false);
  const [joinedCollapsed, setJoinedCollapsed] = useState(false);
  const [departmentCollapsed, setDepartmentCollapsed] = useState(false);
  const [createdSortBy, setCreatedSortBy] = useState<SpaceSortType>(SpaceSortType.UPDATE_TIME);
  const [joinedSortBy, setJoinedSortBy] = useState<SpaceSortType>(SpaceSortType.UPDATE_TIME);
  const [departmentSortBy, setDepartmentSortBy] = useState<SpaceSortType>(SpaceSortType.UPDATE_TIME);
  const [isListScrolling, setIsListScrolling] = useState(false);
  const listScrollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Scrolling container ref — drives the dynamic, scroll-following name ellipsis.
  const listScrollRef = useRef<HTMLDivElement>(null);
  useDynamicEllipsis(listScrollRef);

  const queryClient = useQueryClient();

  const lists = useKnowledgeSpaceLists({
    mineOrder: createdSortBy,
    joinedOrder: joinedSortBy,
    departmentOrder: departmentSortBy,
  });
  const {
    mine: { data: createdSpaces = [], isLoading: isCreatedLoading },
    joined: { data: joinedSpaces = [], isLoading: isJoinedLoading },
    department: { data: departmentSpaces = [], isLoading: isDepartmentLoading },
    error: spacesError,
    retry: retrySpaces,
  } = lists;

  // Refresh the space rows when their first child folder is created or removed.
  useEffect(() => {
    const refreshRoots = (event: Event) => {
      const id = (event as CustomEvent<KnowledgeSpaceFilesRefreshEventDetail>).detail?.spaceId;
      void queryClient.invalidateQueries({
        queryKey: ["knowledgeSpaces"],
        predicate: ({ state }) => !!(state.data as SpaceListCache | undefined)?.pages.some((page) =>
          page.rows.some((space) => space.hasChildFolders != null && (id == null || space.id === String(id))),
        ),
      });
    };
    window.addEventListener(KNOWLEDGE_SPACE_FILES_REFRESH_EVENT, refreshRoots);
    return () => window.removeEventListener(KNOWLEDGE_SPACE_FILES_REFRESH_EVENT, refreshRoots);
  }, [queryClient]);

  // Filter department spaces out of other sections to avoid duplication
  const departmentSpaceIds = useMemo(() => new Set(departmentSpaces.map((s) => s.id)), [departmentSpaces]);
  const filteredCreatedSpaces = useMemo(() => createdSpaces.filter((s) => !departmentSpaceIds.has(s.id)), [createdSpaces, departmentSpaceIds]);
  const filteredJoinedSpaces = useMemo(() => joinedSpaces.filter((s) => !departmentSpaceIds.has(s.id)), [joinedSpaces, departmentSpaceIds]);
  const permissionSpaceIds = useMemo(
    () =>
      Array.from(
        new Set([
          ...departmentSpaces.map((s) => s.id),
          ...filteredCreatedSpaces.map((s) => s.id),
          ...filteredJoinedSpaces.map((s) => s.id),
        ]),
      ),
    [departmentSpaces, filteredCreatedSpaces, filteredJoinedSpaces],
  );
  const {
    actions: spaceActions,
    ensureSpaceActions,
    isSpaceActionsPending,
  } = useKnowledgeSpaceActions(permissionSpaceIds);

  const getItemPermissions = (space: KnowledgeSpace) => {
    const canEditSpace = hasKnowledgeSpaceAction(spaceActions, space.id, "edit");
    const canDeleteSpace = hasKnowledgeSpaceAction(spaceActions, space.id, "delete");
    const canManageMembers = hasKnowledgeSpaceAction(spaceActions, space.id, "manage_permission");
    const permissionsLoading = isSpaceActionsPending(space.id);
    return { canEditSpace, canDeleteSpace, canManageMembers, permissionsLoading };
  };

  // CRUD operations with optimistic updates (mirrors useChannelActions)
  const { deletion, handleDeleteSpace, handleLeaveSpace, handlePinSpace } = useSpaceActions({
    activeSpaceId,
    createdSpaces: filteredCreatedSpaces,
    joinedSpaces: filteredJoinedSpaces,
    departmentSpaces,
    onSpaceSelect,
    onActiveSpaceUpdate,
  });

  // Set a section's sort field to a specific value (chosen from the sort dropdown).
  const setSort = (type: "created" | "joined" | "department", value: SpaceSortType) => {
    if (type === "created") {
      if (value === createdSortBy) return;
      queryClient.removeQueries({ queryKey: ["knowledgeSpaces", "mine", createdSortBy] });
      setCreatedSortBy(value);
    } else if (type === "department") {
      if (value === departmentSortBy) return;
      queryClient.removeQueries({ queryKey: ["knowledgeSpaces", "department", departmentSortBy] });
      setDepartmentSortBy(value);
    } else {
      if (value === joinedSortBy) return;
      queryClient.removeQueries({ queryKey: ["knowledgeSpaces", "joined", joinedSortBy] });
      setJoinedSortBy(value);
    }
  };

  // Sort options shown in every section header's sort dropdown.
  const sortOptions = [
    { value: SpaceSortType.UPDATE_TIME, label: localize("com_knowledge.recently_updated") },
    { value: SpaceSortType.NAME, label: localize("com_knowledge.name") },
  ];

  // Render a single space row: card layout on the full-page list, compact row in the drawer.
  const renderSpaceItem = (s: KnowledgeSpace, sectionType: "created" | "joined" | "department") =>
    mode === "page" ? (
      <KnowledgeSpaceCardItem
        key={s.id}
        space={s}
        type={sectionType}
        isActive={s.id === activeSpaceId}
        onSelect={onSpaceSelect}
        onDelete={handleDeleteSpace}
        onLeave={handleLeaveSpace}
        onPin={(id, pinned) => handlePinSpace(id, pinned, sectionType)}
        onSettings={onSpaceSettings}
        onMenuOpen={() => ensureSpaceActions(s.id)}
        {...getItemPermissions(s)}
      />
    ) : (
      <KnowledgeSpaceItem
        key={s.id}
        space={s}
        type={sectionType}
        isActive={s.id === activeSpaceId}
        onSelect={onSpaceSelect}
      />
    );

  const sections: KnowledgeSpaceSection[] = [
    {
      type: "department",
      title: localize("com_knowledge.department_spaces"),
      spaces: departmentSpaces,
      loading: isDepartmentLoading,
      collapsed: departmentCollapsed,
      onToggle: () => setDepartmentCollapsed(!departmentCollapsed),
      sortValue: departmentSortBy,
      loadMore: lists.department.loadMore,
    },
    {
      type: "created",
      title: localize("com_knowledge.created_by_me"),
      spaces: filteredCreatedSpaces,
      loading: isCreatedLoading,
      collapsed: createdCollapsed,
      onToggle: () => setCreatedCollapsed(!createdCollapsed),
      sortValue: createdSortBy,
      loadMore: lists.mine.loadMore,
    },
    {
      type: "joined",
      title: localize("com_knowledge.joined_by_me"),
      spaces: filteredJoinedSpaces,
      loading: isJoinedLoading,
      collapsed: joinedCollapsed,
      onToggle: () => setJoinedCollapsed(!joinedCollapsed),
      sortValue: joinedSortBy,
      loadMore: lists.joined.loadMore,
    },
  ];

  const handleListScroll = () => {
    setIsListScrolling(true);
    if (listScrollTimerRef.current) clearTimeout(listScrollTimerRef.current);
    listScrollTimerRef.current = setTimeout(() => setIsListScrolling(false), 500);
  };

  return (
    <div className="relative h-full min-h-0 w-full shrink-0">
      <div className="flex h-full w-full flex-col overflow-hidden bg-white">
        <div className="min-h-0 flex-1">
          <div
            ref={listScrollRef}
            className="h-full overflow-auto overscroll-y-contain scroll-on-scroll pb-5 [container-type:inline-size]"
            onScroll={handleListScroll}
            data-scrolling={isListScrolling ? "true" : "false"}
          >
            {/* Single shared w-max wrapper around ALL sections so every item
                            (regardless of section) aligns to the global widest. Section
                            headers inside this wrapper use width: 100cqi to stay at the
                            scroll container's visible width — that lets sticky-left/top
                            keep them pinned to the viewport edges even while items
                            horizontally overflow. */}
            <div className={cn("w-max min-w-full", mode === "page" && "flex min-h-full flex-col")}>
              {spacesError ? <ApiRequestFailure error={spacesError} onRetry={retrySpaces} /> : (
              <KnowledgeSpaceSections
                sections={sections}
                sortOptions={sortOptions}
                onSortChange={setSort}
                renderSpaceItem={renderSpaceItem}
                onCreateSpace={onCreateSpace}
                onKnowledgeSquare={onKnowledgeSquare}
                mode={mode}
              />
              )}
            </div>
          </div>
        </div>
      </div>
      <KnowledgeDeletionDialog operation={deletion} />
    </div>
  );
}
