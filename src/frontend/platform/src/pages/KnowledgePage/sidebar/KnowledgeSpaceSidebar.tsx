import { refreshNavigation } from "./refreshNavigation";
import {
  Button,
  Dropdown,
  DropdownItem,
  SearchInput,
  Tooltip,
  TreeNavigationLoading,
  TreeNavigationLoadingScope,
  TreeNavigation,
  TreeNavigationGroup,
  TreeNavigationGroupAction,
  TreeNavigationList,
  TreeNavigationMenu,
  TreeNavigationNode,
  TreeNavigationStatus,
} from "@bisheng/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { userContext } from "@/contexts/userContext";
import type { KnowledgeSpaceInfo } from "@/controllers/API/knowledgeSpace";
import {
  setNavigationSpacePin,
  type SpaceSection,
  type SpaceSort,
} from "@/controllers/API/knowledgeSpaceNavigation";
import {
  knowledgeQueryKeys,
  type KnowledgeQueryScope,
} from "@/controllers/hooks/knowledge";
import { showApiError } from "@/controllers/request";
import {
  KnowledgeFolderTree,
  knowledgeTreeNodeKey,
  type KnowledgeTreeExpansion,
} from "./KnowledgeFolderTree";
import { KnowledgeSidebarPane } from "./KnowledgeSidebarPane";
import { KnowledgeSpaceCatalogFilter } from "./KnowledgeSpaceCatalogFilter";
import { FileAbnormalStatusCell } from "../components/FileAbnormalStatusCell";
import { KnowledgeScopeUnavailable } from "../components/KnowledgeScopeUnavailable";
import { useNavigationPages, useSpaceCatalog } from "./useSpaceCatalog";
import { useSpaceActions } from "../hooks/useSpaceActions";
import { useSpaceFolderPath } from "../hooks/useSpaceFolderPath";
import { useSpaceCopyTasks } from "../useSpaceCopyTasks";
import { useSpaceDeletionActive } from "@/store/knowledgeSpaceDeletion";
import type { SpaceCopyTask } from "@/controllers/API/knowledgeCopy";

export interface KnowledgeSpaceSidebarProps {
  onBackToKnowledge?: () => void;
  scope: KnowledgeQueryScope;
  spaceId?: number;
  parentId?: number | null;
  canCopy: boolean;
  onCreate?: () => void;
  onSelect: (spaceId: number, parentId: number | null) => void;
  onDeleted?: (id: number) => void;
}

type SidebarSection = SpaceSection | "personal";
const ordinarySections: readonly SpaceSection[] = [
  "department",
  "created",
  "joined",
];
const adminSections: readonly SidebarSection[] = ["department", "personal"];
const sorts: readonly SpaceSort[] = ["update_time", "create_time", "name"];

interface SpaceMenuProps {
  renderActions: (item: KnowledgeSpaceInfo) => ReactNode;
  onMenuOpen: (item: KnowledgeSpaceInfo, open: boolean) => void;
}
interface SpaceItemProps
  extends KnowledgeSpaceSidebarProps, SpaceMenuProps, KnowledgeTreeExpansion {
  item: KnowledgeSpaceInfo & { copyTask?: SpaceCopyTask };
  section: SidebarSection;
  path: readonly number[];
}

function SpaceItem({ item, section, path, ...props }: SpaceItemProps) {
  const { t } = useTranslation("knowledge");
  const client = useQueryClient();
  const active = props.spaceId === item.id;
  const deleting = useSpaceDeletionActive(props.scope, item.id);
  useEffect(() => {
    if (deleting) void client.cancelQueries({ queryKey: knowledgeQueryKeys.space(props.scope, item.id) });
  }, [client, deleting, props.scope, item.id]);
  const initializing = item.copyTask
    ? item.copyTask.state !== 1
    : item.state === 2;
  const key = knowledgeTreeNodeKey(item.id);
  const expanded = props.expandedKeys.has(key);
  const { onExpansionChange } = props;
  useEffect(() => {
    if (expanded && item.has_child_folders === false) onExpansionChange(key, false);
  }, [expanded, item.has_child_folders, key, onExpansionChange]);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const pin = useMutation({
    mutationFn: () => setNavigationSpacePin(item.id, !item.is_pinned),
    onSuccess: () => section === "personal" ? undefined : refreshNavigation(client, props.scope, item.id, { pin: section }),
    onError: (error) => {
      if (live.current) showApiError(error);
    },
  });
  const selected = active && props.parentId == null;
  return (
    <TreeNavigationNode
      hasChildren={item.has_child_folders}
      name={item.name}
      current={selected ? "page" : false}
      icon={
        section === "department" ? <Outlined.City /> : <Outlined.Notebook />
      }
      marker={
        <>
          {(item.copyTask || item.state === 2) && (
            <span role="status" className="text-caption text-text-3">
              {t(
                item.copyTask?.phase === "failed"
                  ? "space_copy_ui.failed"
                  : "space_copy_ui.in_progress",
              )}
            </span>
          )}
          {item.is_pinned && <Outlined.Pin aria-hidden />}
          {props.scope.view === "admin" && (
            <FileAbnormalStatusCell
              hasAbnormalFiles={item.has_abnormal_files}
            />
          )}
        </>
      }
      onSelect={() => props.onSelect(item.id, null)}
      disclosure={
        initializing
          ? undefined
          : {
              expanded,
              label: `${t(expanded ? "sidebar.collapse" : "sidebar.expand")} ${item.name}`,
              onToggle: () => props.onExpansionChange(key, !expanded),
            }
      }
      actions={
        !initializing && (
          <TreeNavigationMenu
            label={`${t("more", { ns: "bs" })} ${item.name}`}
            onOpenChange={(open) => props.onMenuOpen(item, open)}
            menu={
              <>
                {props.scope.view === "ordinary" && (
                  <DropdownItem
                    disabled={pin.isLoading}
                    icon={
                      item.is_pinned ? <Outlined.PinOff /> : <Outlined.Pin />
                    }
                    onSelect={() => pin.mutate()}
                  >
                    {t(item.is_pinned ? "sidebar.unpin" : "sidebar.pin")}
                  </DropdownItem>
                )}
                {props.renderActions(item)}
              </>
            }
          />
        )
      }
    >
      {expanded && !initializing && !deleting && (
        <KnowledgeFolderTree
          scope={props.scope}
          spaceId={item.id}
          parentId={null}
          selectedId={active ? (props.parentId ?? null) : null}
          path={active ? path : []}
          expandedKeys={props.expandedKeys}
          onExpansionChange={props.onExpansionChange}
          onSelect={props.onSelect}
        />
      )}
    </TreeNavigationNode>
  );
}

interface SectionProps
  extends KnowledgeSpaceSidebarProps, SpaceMenuProps, KnowledgeTreeExpansion {
  keyword: string;
  hasAbnormal: boolean;
  awaitingDepartment: boolean;
  collapsed: boolean;
  onFold: (section: SidebarSection, button: HTMLButtonElement, bottomPinned: boolean) => void;
  setCollapsed: (section: SidebarSection, value: boolean) => void;
  sort: SpaceSort;
  setSort: (value: SpaceSort) => void;
  listing: ReturnType<typeof useSpaceCatalog> | ReturnType<typeof useNavigationPages>;
  legacyGroups: ReadonlyMap<number, { section: SpaceSection; pinned?: boolean }>;
  searchTail: boolean;
  userId?: number;
  section: SidebarSection;
  path: readonly number[];
}

const ROOT_BLOCK_SIZE = 32;

// Only collapsed roots have a fixed height. Keep interactive branches mounted.
function SpaceBlock({ count, keep, children }: {
  count: number;
  keep: boolean;
  children: (menu: (open: boolean) => void) => ReactNode;
}) {
  const ref = useRef<HTMLLIElement>(null);
  const [near, setNear] = useState(false);
  const [focused, setFocused] = useState(false);
  const [menu, setMenu] = useState(false);
  const mounted = keep || near || focused || menu || typeof IntersectionObserver === "undefined";
  useEffect(() => {
    const element = ref.current;
    if (keep || !element || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setNear(entry.isIntersecting), {
      root: element.closest("nav"), rootMargin: "600px 0px",
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [keep]);
  return (
    <li ref={ref} role="presentation"
      onFocusCapture={() => setFocused(true)}
      onBlurCapture={(event) => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setFocused(false);
      }}
      style={mounted ? undefined : { height: `calc((var(--tree-row-height) + 2px) * ${count} - 2px)` }}
    >
      {mounted && <TreeNavigationList role="presentation">{children(setMenu)}</TreeNavigationList>}
    </li>
  );
}

function SpaceSectionList({
  section,
  path,
  keyword,
  hasAbnormal,
  listing,
  legacyGroups,
  awaitingDepartment,
  collapsed,
  onFold,
  setCollapsed,
  sort,
  setSort,
  searchTail,
  userId,
  onCreate,
  ...props
}: SectionProps) {
  const { t } = useTranslation("knowledge");
  const copies = useSpaceCopyTasks(props.scope);
  const ordinary = props.scope.view === "ordinary";
  const searching = ordinary && !!keyword;
  const rows = useMemo(() => {
    const copyById = new Map(copies.data?.map((task) => [task.id, task]));
    const pageRows = listing.data?.pages.flatMap((page) => page.data) ?? [];
    const source = ordinary && !searching ? pageRows : pageRows.filter((row) => {
      if (!ordinary) return (row.space_kind === "department") === (section === "department");
      const legacy = !row.space_kind && legacyGroups.get(row.id);
      if (legacy) return legacy.section === section;
      if (row.space_kind === "department") return section === "department";
      return section === (userId != null && row.user_id === userId ? "created" : "joined");
    });
    const pending =
      !hasAbnormal && (section === "created" || section === "personal")
        ? (copies.data ?? []).filter((task) =>
            task.name.toLocaleLowerCase().includes(keyword.toLocaleLowerCase()),
          )
        : [];
    const rows = [
      ...new Map(
        [...source, ...pending]
          .filter(
            (item) =>
              Number.isSafeInteger(item.id) &&
              item.id > 0 &&
              (item.tenant_id == null || item.tenant_id === props.scope.tenantId),
          )
          .map((item) => [
            item.id,
            {
              ...item,
              copyTask: copyById.get(item.id),
              ...(searching
                ? {
                    is_pinned:
                      legacyGroups.get(item.id)?.pinned ?? item.is_pinned,
                  }
                : {}),
            },
          ]),
      ).values(),
    ];
    if (searching || pending.length > 0)
      rows.sort((a, b) => {
        const pinned =
          ordinary
            ? Number(b.is_pinned === true) - Number(a.is_pinned === true)
            : 0;
        return (
          pinned ||
          (sort === "name"
            ? a.name.localeCompare(b.name)
            : String(b[sort] ?? "").localeCompare(String(a[sort] ?? ""))) ||
          b.id - a.id
        );
      });
    return rows;
  }, [copies.data, hasAbnormal, keyword, legacyGroups, listing.data, ordinary, props.scope.tenantId, searching, section, sort, userId]);
  const blocks = useMemo(() => {
    const result: (typeof rows)[] = [];
    for (let i = 0; i < rows.length; i += ROOT_BLOCK_SIZE) result.push(rows.slice(i, i + ROOT_BLOCK_SIZE));
    return result;
  }, [rows]);
  const loading = awaitingDepartment || listing.isInitialLoading;
  const failed = listing.isError;
  const retry = listing.data && listing.hasNextPage ? listing.fetchNextPage : listing.refetch;
  const sentinel = useRef<HTMLSpanElement>(null);
  const { hasNextPage, isFetching, fetchNextPage, data, isFetchingNextPage } = listing;
  const autoLoad = !collapsed && hasNextPage && (!searching || searchTail);
  const [keepSkeleton, setKeepSkeleton] = useState(false);
  useEffect(() => {
    if (!autoLoad || failed) {
      setKeepSkeleton(false);
      return;
    }
    // Bridge consecutive requests only after the tree's 300 ms placeholder delay.
    const timer = window.setTimeout(
      () => setKeepSkeleton(isFetchingNextPage),
      isFetchingNextPage ? 300 : 100,
    );
    return () => window.clearTimeout(timer);
  }, [autoLoad, failed, isFetchingNextPage]);
  useEffect(() => {
    const target = sentinel.current;
    if (!target || !autoLoad || failed || isFetching || typeof IntersectionObserver === "undefined") return;
    let active = true;
    const observer = new IntersectionObserver((entries) => {
      if (active && entries.some((entry) => entry.isIntersecting))
        void fetchNextPage({ cancelRefetch: false }).catch(showApiError);
    }, { root: target.closest("nav"), rootMargin: "0px 0px 200px" });
    observer.observe(target);
    return () => {
      active = false;
      observer.disconnect();
    };
  }, [autoLoad, failed, isFetching, fetchNextPage, data]);
  const active = rows.some((item) => item.id === props.spaceId);
  useEffect(() => {
    if (active) setCollapsed(section, false);
  }, [active, props.spaceId, props.parentId, section, setCollapsed]);

  return (
    <TreeNavigationGroup
      label={t(`sidebar.${section}`)}
      expanded={!collapsed}
      onToggle={(button, bottomPinned) => onFold(section, button, bottomPinned)}
      pin={section === "department" ? "first" : section === "created" ? "middle" : "last"}
      actions={
        <>
          {section === "created" && onCreate && (
            <Tooltip content={t("f118.create_space")}>
              <TreeNavigationGroupAction
                aria-label={t("f118.create_space")}
                onClick={onCreate}
              >
                <Outlined.Plus aria-hidden />
              </TreeNavigationGroupAction>
            </Tooltip>
          )}
          <Dropdown
            align="end"
            menu={sorts.map((value) => (
              <DropdownItem
                key={value}
                checked={sort === value}
                onSelect={() => setSort(value)}
              >
                {t(`sidebar.sort_${value}`)}
              </DropdownItem>
            ))}
          >
            <TreeNavigationGroupAction
              aria-label={`${t("sidebar.sort")} ${t(`sidebar.${section}`)}`}
            >
              <Outlined.Sort aria-hidden />
            </TreeNavigationGroupAction>
          </Dropdown>
        </>
      }
    >
      <TreeNavigationList loading={loading}>
        {blocks.map((block, index) => (
          <SpaceBlock
            key={block[0].id}
            count={block.length}
            keep={rows.length <= 400 || index === 0 || block.some((item) =>
              item.id === props.spaceId || props.expandedKeys.has(knowledgeTreeNodeKey(item.id)))}
          >
            {(setMenu) => block.map((item) => (
              <SpaceItem
                key={item.id}
                {...props}
                section={section}
                item={item}
                path={path}
                onMenuOpen={(row, open) => {
                  setMenu(open);
                  props.onMenuOpen(row, open);
                }}
              />
            ))}
          </SpaceBlock>
        ))}
        {autoLoad && !failed && (
          <li>
            <span ref={sentinel} aria-hidden className="block h-px" />
            {(isFetchingNextPage || keepSkeleton) && (
              <TreeNavigationLoadingScope label={t("sidebar.loading")}>
                <TreeNavigationLoading as="div" />
              </TreeNavigationLoadingScope>
            )}
          </li>
        )}
        {failed && (
          <TreeNavigationStatus>
            <span>{t("sidebar.load_failed")}</span>
            <Button
              variant="text"
              onClick={() => {
                void retry().catch(showApiError);
              }}
            >
              {t("retry")}
            </Button>
          </TreeNavigationStatus>
        )}
        {!loading && !failed && rows.length === 0 && (
          <TreeNavigationStatus>
            <div className="flex min-h-20 items-center justify-center text-center">
              {t("sidebar.empty")}
            </div>
          </TreeNavigationStatus>
        )}
      </TreeNavigationList>
    </TreeNavigationGroup>
  );
}

function ScopedKnowledgeSpaceSidebar(props: KnowledgeSpaceSidebarProps) {
  const { t } = useTranslation("knowledge");
  const [search, setSearch] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  useLayoutEffect(() => {
    if (searchOpen) searchRef.current?.focus({ preventScroll: true });
  }, [searchOpen]);
  const [keyword, setKeyword] = useState("");
  const [hasAbnormal, setHasAbnormal] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setKeyword(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  const { user } = useContext(userContext);
  const [collapsed, setCollapsed] = useState<Partial<Record<SidebarSection, boolean>>>({});
  const setSectionCollapsed = useCallback((section: SidebarSection, value: boolean) => {
    setCollapsed((prev) => !!prev[section] === value ? prev : { ...prev, [section]: value });
  }, []);
  const [sort, setSort] = useState<Partial<Record<SidebarSection, SpaceSort>>>({});
  const admin = props.scope.view === "admin";
  const groups = {
    department: useNavigationPages(props.scope, "department", !collapsed.department, sort.department),
    created: useNavigationPages(props.scope, "created", !collapsed.created, sort.created),
    joined: useNavigationPages(props.scope, "joined", !collapsed.joined, sort.joined),
  };
  // Legacy /list lacks kind and pin metadata. Use its matching full navigation arrays only during search.
  const legacyDepartment = groups.department.data?.pages[0]?.legacy;
  const legacyCreated = groups.created.data?.pages[0]?.legacy;
  const legacyJoined = groups.joined.data?.pages[0]?.legacy;
  const legacyGroups = useMemo(() => {
    const result = new Map<number, { section: SpaceSection; pinned?: boolean }>();
    if (!admin && keyword) {
      const legacy = { department: legacyDepartment, created: legacyCreated, joined: legacyJoined };
      for (const section of ordinarySections) {
        for (const row of legacy[section] ?? []) result.set(row.id, { section, pinned: row.is_pinned });
      }
    }
    return result;
  }, [admin, keyword, legacyDepartment, legacyCreated, legacyJoined]);
  const catalog = useSpaceCatalog(
    props.scope, keyword, admin ? !collapsed.department : !!keyword,
    hasAbnormal, admin ? "department" : undefined, admin ? sort.department : undefined,
  );
  const showPersonal = collapsed.department || !!keyword ||
    (catalog.isSuccess && !catalog.hasNextPage);
  const personal = useSpaceCatalog(
    props.scope, keyword, admin && showPersonal && !collapsed.personal,
    hasAbnormal, "normal", sort.personal,
  );
  const { spaceId, parentId, scope } = props;
  const initialSpaceHandled = useRef(spaceId !== undefined);
  // The initial route expands its space after the sections resolve. Keep the
  // same 300ms threshold until the user starts a separate navigation.
  const [initialExpansion, setInitialExpansion] = useState(true);
  // Preview both groups without starting personal pagination before departments finish.
  const previewGroups = admin && initialExpansion && !keyword && catalog.isInitialLoading;
  const sections: readonly SidebarSection[] = admin ? adminSections : ordinarySections;
  const searchTail = [...sections].reverse().find((key) => !collapsed[key]);
  const initialGroupsLoading = admin
    ? previewGroups || personal.isInitialLoading
    : ordinarySections.some((key) => groups[key].isInitialLoading);
  const savedTop = useRef<Partial<Record<SidebarSection, number>>>({});
  const pendingScroll = useRef<{ viewport: HTMLElement; top: number } | null>(null);
  useLayoutEffect(() => {
    if (pendingScroll.current) {
      const { viewport, top } = pendingScroll.current;
      viewport.scrollTop = top;
      pendingScroll.current = null;
    }
  }, [collapsed]);
  useLayoutEffect(() => {
    savedTop.current = {};
  }, [keyword, hasAbnormal, sort]);

  function fold(section: SidebarSection, button: HTMLButtonElement, bottomPinned: boolean) {
    const viewport = button.closest("nav");
    if (!viewport) return;
    const before = sections.slice(0, sections.indexOf(section));
    const pendingPersonal = section === "personal" && !showPersonal && !previewGroups;
    if (bottomPinned || pendingPersonal) {
      const next = { ...collapsed, [section]: false };
      for (const key of before) {
        if (!collapsed[key]) savedTop.current[key] = viewport.scrollTop;
        next[key] = true;
      }
      pendingScroll.current = { viewport, top: 0 };
      setCollapsed(next);
      return;
    }
    if (!collapsed[section]) savedTop.current[section] = viewport.scrollTop;
    if (collapsed[section] || section === "department") {
      const top = collapsed[section] ? savedTop.current[section] ?? viewport.scrollTop : 0;
      pendingScroll.current = { viewport, top };
    }
    setSectionCollapsed(section, !collapsed[section]);
  }
  const [expandedKeys, setExpandedKeys] = useState(
    () => new Set(spaceId === undefined ? [] : [knowledgeTreeNodeKey(spaceId)]),
  );
  const handleExpansionChange = useCallback(
    (key: string, expanded: boolean) => {
      setExpandedKeys((previous) => {
        const next = new Set(previous);
        if (expanded) next.add(key);
        else next.delete(key);
        return next;
      });
    },
    [],
  );
  const actions = useSpaceActions(scope, {
    canCopy: props.canCopy,
    onDeleted: props.onDeleted,
  });
  const client = useQueryClient();
  const { identityKey, tenantId, managementTenantId, view } = scope;
  const prefix = useMemo(
    () =>
      knowledgeQueryKeys.scope({
        identityKey,
        tenantId,
        managementTenantId,
        view,
      }),
    [identityKey, tenantId, managementTenantId, view],
  );
  useEffect(
    () => () => {
      // Retire pending navigation reads even if a user switches A -> B -> A quickly.
      const predicate = (query: { queryKey: readonly unknown[] }) =>
        prefix.every((part, index) => query.queryKey[index] === part) &&
        query.queryKey.some(
          (part) => typeof part === "string" && part.startsWith("navigation-"),
        );
      void client.cancelQueries({ predicate });
      client.removeQueries({ predicate });
    },
    [client, prefix],
  );
  const parents = useSpaceFolderPath(scope, spaceId, parentId);
  useLayoutEffect(() => {
    if (
      spaceId === undefined ||
      (parentId == null && initialSpaceHandled.current)
    )
      return;
    initialSpaceHandled.current = true;
    const ancestors =
      parents.data?.filter((folder) => folder.id !== parentId) ?? [];
    setExpandedKeys(
      (previous) =>
        new Set([
          ...previous,
          knowledgeTreeNodeKey(spaceId),
          ...ancestors.map((folder) =>
            knowledgeTreeNodeKey(spaceId, folder.id),
          ),
        ]),
    );
  }, [spaceId, parentId, parents.data]);
  const path = parents.data?.map((folder) => folder.id) ?? [];
  const handleSelect = (id: number, folderId: number | null) => {
    initialSpaceHandled.current = true;
    props.onSelect(id, folderId);
  };
  return (
    <>
      <div className={`flex min-h-16 shrink-0 items-center px-2 ${admin ? "justify-end gap-2" : "gap-1"}`}>
        {admin && props.onBackToKnowledge && (
          <Tooltip content={t("backToKnowledge")}>
            <Button variant="text" color="default" iconOnly aria-label={t("backToKnowledge")} onClick={props.onBackToKnowledge}>
              <Outlined.ArrowLeft aria-hidden />
            </Button>
          </Tooltip>
        )}
        <div className="relative flex min-w-0 flex-1 items-center justify-end">
          {admin && props.onBackToKnowledge && (
            <div className="absolute inset-y-0 left-0 right-8 flex items-center gap-2 overflow-hidden">
              <span aria-hidden className="h-3 w-px shrink-0 bg-border-base" />
              <h1 title={t("f118.manage_spaces")} className="truncate text-body font-medium text-text-1">
                {t("f118.manage_spaces")}
              </h1>
            </div>
          )}
          <div className={admin
            ? `relative shrink-0 bg-bg-page transition-[width] duration-300 ease-out motion-reduce:transition-none ${searchOpen ? "w-full" : "w-8"}`
            : "w-full"}>
            <SearchInput
              ref={searchRef}
              prefixIcon={admin && !searchOpen ? false : undefined}
              size="medium"
              className={admin ? "duration-300 ease-out motion-reduce:transition-none [&>div]:pl-[7px]" : undefined}
              inputClassName={admin ? `transition-opacity duration-200 ease-out motion-reduce:transition-none ${searchOpen ? "opacity-100" : "opacity-0"}` : undefined}
              borderless={admin && !searchOpen}
              aria-hidden={admin && !searchOpen ? true : undefined}
              tabIndex={admin && !searchOpen ? -1 : undefined}
              aria-label={t("sidebar.search")}
              placeholder={t("sidebar.search")}
              value={search}
              onBlur={() => {
                if (admin && !search.trim()) {
                  setSearch("");
                  setSearchOpen(false);
                }
              }}
              onChange={(event) => {
                setInitialExpansion(false);
                setSearch(event.target.value);
              }}
              onSearch={(value) => setKeyword(value.trim())}
            />
            {admin && !searchOpen && (
              <Button
                variant="text"
                color="default"
                iconOnly
                className="absolute inset-y-0 left-0"
                aria-label={t("sidebar.search")}
                onClick={() => setSearchOpen(true)}
              >
                <Outlined.Search aria-hidden />
              </Button>
            )}
          </div>
        </div>
        {admin && (
          <>
            <span aria-hidden className="h-3 w-px shrink-0 bg-fill-3" />
            <KnowledgeSpaceCatalogFilter
              hasAbnormal={hasAbnormal}
              onChange={(value) => {
                setInitialExpansion(false);
                setHasAbnormal(value);
              }}
            />
          </>
        )}
      </div>
      <TreeNavigationLoadingScope
        label={t("sidebar.loading")}
        initialLoading={initialExpansion && !keyword}
        immediate={initialGroupsLoading}
      >
        <TreeNavigation
          showLine={false}
          revealKey={spaceId !== undefined ? knowledgeTreeNodeKey(spaceId, parentId ?? undefined) : undefined}
          onClickCapture={() => setInitialExpansion(false)}
          className="mb-[4px] min-h-0 flex-1"
          aria-label={t("sidebar.navigation")}
        >
          {sections.map((section) => (
            <SpaceSectionList
              key={section}
              {...props}
              section={section}
              path={path}
              onSelect={handleSelect}
              keyword={keyword}
              hasAbnormal={hasAbnormal}
              listing={section === "personal" ? personal : admin || keyword ? catalog : groups[section]}
              legacyGroups={legacyGroups}
              awaitingDepartment={section === "personal" && previewGroups && !showPersonal}
              collapsed={!!collapsed[section] || (section === "personal" && !showPersonal && !previewGroups)}
              onFold={fold}
              setCollapsed={setSectionCollapsed}
              sort={sort[section] ?? "update_time"}
              setSort={(value) => setSort((prev) => ({ ...prev, [section]: value }))}
              searchTail={section === searchTail}
              userId={user?.user_id}
              expandedKeys={expandedKeys}
              onExpansionChange={handleExpansionChange}
              renderActions={actions.render}
              onMenuOpen={actions.load}
            />
          ))}
        </TreeNavigation>
      </TreeNavigationLoadingScope>
      {actions.dialogs}
    </>
  );
}

/** Keep navigation isolated across identity, tenant and ordinary/management views. */
export function KnowledgeSpaceSidebar(props: KnowledgeSpaceSidebarProps) {
  const { scope } = props;
  const hasValidScope =
    Boolean(scope.identityKey) &&
    Number.isSafeInteger(scope.tenantId) &&
    scope.tenantId > 0 &&
    (scope.managementTenantId === null ||
      (Number.isSafeInteger(scope.managementTenantId) && scope.managementTenantId > 0));
  return (
    <KnowledgeSidebarPane>
      {hasValidScope ? (
        <ScopedKnowledgeSpaceSidebar key={JSON.stringify(knowledgeQueryKeys.scope(scope))} {...props} />
      ) : (
        <KnowledgeScopeUnavailable size="panel" />
      )}
    </KnowledgeSidebarPane>
  );
}
