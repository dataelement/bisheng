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
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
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
  listNavigationSpaces,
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
import { useSpaceCatalog } from "./useSpaceCatalog";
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
const ordinarySections: readonly SidebarSection[] = [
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
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const pin = useMutation({
    mutationFn: () => setNavigationSpacePin(item.id, !item.is_pinned),
    onSuccess: () =>
      client.invalidateQueries({
        queryKey: [
          ...knowledgeQueryKeys.scope(props.scope),
          "navigation-sections",
        ],
      }),
    onError: (error) => {
      if (live.current) showApiError(error);
    },
  });
  const selected = active && props.parentId == null;
  return (
    <TreeNavigationNode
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
  setCollapsed: (section: SidebarSection, value: boolean) => void;
  sort: SpaceSort;
  setSort: (value: SpaceSort) => void;
  catalog: ReturnType<typeof useSpaceCatalog>;
  departmentIds: ReadonlySet<number>;
  createdIds: ReadonlySet<number>;
  userId?: number;
  section: SidebarSection;
  path: readonly number[];
}

function SpaceSectionList({
  section,
  path,
  keyword,
  hasAbnormal,
  catalog,
  awaitingDepartment,
  collapsed,
  setCollapsed,
  sort,
  setSort,
  departmentIds,
  createdIds,
  userId,
  onCreate,
  ...props
}: SectionProps) {
  const { t } = useTranslation("knowledge");
  const copies = useSpaceCopyTasks(props.scope);
  const copyById = new Map(copies.data?.map((task) => [task.id, task]));
  const query = useQuery({
    queryKey: [
      ...knowledgeQueryKeys.scope(props.scope),
      "navigation-sections",
      section,
      sort,
    ],
    queryFn: () => listNavigationSpaces(section as SpaceSection, sort),
    enabled: props.scope.view === "ordinary",
    keepPreviousData: false,
    retry: false,
    cacheTime: 0,
  });
  useEffect(() => {
    if (query.error) showApiError(query.error);
  }, [query.error]);
  const catalogMode = props.scope.view === "admin" || keyword !== "";
  const source = catalogMode
    ? (catalog.data?.pages.flatMap((page) => page.data) ?? []).filter((row) => {
        if (props.scope.view === "admin")
          return (
            (row.space_kind === "department") === (section === "department")
          );
        const department = departmentIds.has(row.id);
        const created =
          createdIds.has(row.id) ||
          (typeof userId === "number" && row.user_id === userId);
        if (section === "department") return department;
        return !department && (section === "created" ? created : !created);
      })
    : (query.data ?? []);
  const navigation = new Map(query.data?.map((row) => [row.id, row]));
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
            ...navigation.get(item.id),
            ...item,
            copyTask: copyById.get(item.id),
            ...(props.scope.view === "ordinary" && keyword
              ? {
                  is_pinned:
                    navigation.get(item.id)?.is_pinned ?? item.is_pinned,
                }
              : {}),
          },
        ]),
    ).values(),
  ];
  if ((catalogMode && props.scope.view === "ordinary") || pending.length > 0)
    rows.sort((a, b) => {
      const pinned =
        props.scope.view === "ordinary"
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
  const loading = catalogMode
    ? awaitingDepartment || catalog.isInitialLoading
    : query.isInitialLoading;
  const failed = catalogMode ? catalog.isError : query.isError;
  const retry = !catalogMode ? query.refetch
    : catalog.data && catalog.hasNextPage ? catalog.fetchNextPage : catalog.refetch;
  const sentinel = useRef<HTMLSpanElement>(null);
  const { hasNextPage, isFetching, fetchNextPage, data } = catalog;
  const autoLoad = props.scope.view === "admin" && !collapsed && hasNextPage;
  const [keepSkeleton, setKeepSkeleton] = useState(false);
  useEffect(() => {
    if (!autoLoad || failed) {
      setKeepSkeleton(false);
      return;
    }
    // Bridge consecutive requests only after the tree's 300 ms placeholder delay.
    const timer = window.setTimeout(
      () => setKeepSkeleton(catalog.isFetchingNextPage),
      catalog.isFetchingNextPage ? 300 : 100,
    );
    return () => window.clearTimeout(timer);
  }, [autoLoad, failed, catalog.isFetchingNextPage]);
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
      onToggle={() => setCollapsed(section, !collapsed)}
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
        {rows.map((item) => (
          <SpaceItem
            key={item.id}
            {...props}
            section={section}
            item={item}
            path={path}
          />
        ))}
        {autoLoad && !failed && (
          <li>
            <span ref={sentinel} aria-hidden className="block h-px" />
            {(catalog.isFetchingNextPage || keepSkeleton) && (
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
  const department = useQuery({
    queryKey: [
      ...knowledgeQueryKeys.scope(props.scope),
      "navigation-sections",
      "department",
      "update_time",
    ],
    queryFn: () => listNavigationSpaces("department", "update_time"),
    enabled: props.scope.view === "ordinary",
    staleTime: 30_000,
    cacheTime: 0,
    retry: false,
  });
  const created = useQuery({
    queryKey: [
      ...knowledgeQueryKeys.scope(props.scope),
      "navigation-sections",
      "created",
      "update_time",
    ],
    queryFn: () => listNavigationSpaces("created", "update_time"),
    enabled: props.scope.view === "ordinary",
    staleTime: 30_000,
    cacheTime: 0,
    retry: false,
  });
  const createdIds = new Set(created.data?.map((row) => row.id));
  const departmentIds = new Set(department.data?.map((row) => row.id));
  const [collapsed, setCollapsed] = useState<Partial<Record<SidebarSection, boolean>>>({});
  const setSectionCollapsed = useCallback((section: SidebarSection, value: boolean) => {
    setCollapsed((prev) => !!prev[section] === value ? prev : { ...prev, [section]: value });
  }, []);
  const [sort, setSort] = useState<Partial<Record<SidebarSection, SpaceSort>>>({});
  const admin = props.scope.view === "admin";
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
  const sections = admin
    ? adminSections.filter((section) => section !== "personal" || showPersonal || previewGroups)
    : ordinarySections;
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
              <button
                type="button"
                className="absolute inset-y-0 left-0 w-8 rounded-md hover:bg-fill-1/50 focus-visible:shadow-focus"
                aria-label={t("sidebar.search")}
                onClick={() => setSearchOpen(true)}
              />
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
        immediate={admin && (previewGroups || personal.isInitialLoading)}
      >
        <TreeNavigation
          showLine={false}
          onClickCapture={() => setInitialExpansion(false)}
          className="min-h-0 flex-1 pb-5"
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
              catalog={section === "personal" ? personal : catalog}
              awaitingDepartment={section === "personal" && previewGroups && !showPersonal}
              collapsed={!!collapsed[section]}
              setCollapsed={setSectionCollapsed}
              sort={sort[section] ?? "update_time"}
              setSort={(value) => setSort((prev) => ({ ...prev, [section]: value }))}
              departmentIds={departmentIds}
              createdIds={createdIds}
              userId={user?.user_id}
              expandedKeys={expandedKeys}
              onExpansionChange={handleExpansionChange}
              renderActions={actions.render}
              onMenuOpen={actions.load}
            />
          ))}
          {!admin && catalog.hasNextPage && (
            <TreeNavigationList>
              <TreeNavigationStatus>
                <Button
                  variant="text"
                  loading={catalog.isFetchingNextPage}
                  onClick={() => {
                    void catalog.fetchNextPage().catch(showApiError);
                  }}
                >
                  {t("sidebar.more_spaces")}
                </Button>
              </TreeNavigationStatus>
            </TreeNavigationList>
          )}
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
