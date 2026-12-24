import { departmentDisplayName } from "./departmentDisplayName";
import {
  Button, SearchInput, Tag, TreeNavigation, TreeNavigationList, TreeNavigationLoading,
  TreeNavigationLoadingScope, TreeNavigationNode, TreeNavigationStatus,
} from "@bisheng/ui";

import { DepartmentTreeNode } from "@/types/api/department";
import { cn } from "@/utils";
import { Outlined } from "bisheng-icons";
import { SubjectSearchStatus } from "../selectComponent/SubjectSearchStatus";

import { locationContext } from "@/contexts/locationContext";
import { useContext, useMemo, type ReactNode, type WheelEvent } from "react";
import { useTranslation } from "react-i18next";
import { LazyDepartmentTree as LazyTreeController } from "./useLazyDepartmentTree";

/** Per-level indent (px), so parent/child nesting reads at a glance. */
const TREE_INDENT_PER_LEVEL = 22

interface LazyDepartmentTreeProps {
  controller: LazyTreeController
  /** Compact navigation rows for the organization sidebar. */
  variant?: "navigation"
  /** dept_id of the currently selected row (for the highlight). */
  selectedDeptId?: string | null
  onSelect?: (node: DepartmentTreeNode) => void
  /** Show the built-in search box (default true). */
  showSearch?: boolean
  searchPlaceholder?: string
  /** Leading slot per row (e.g. a checkbox/radio in pickers). */
  renderRowPrefix?: (node: DepartmentTreeNode) => ReactNode
  /** Trailing slot per row (e.g. TreeNavigationMenu in the navigation tree). */
  renderRowSuffix?: (node: DepartmentTreeNode) => ReactNode
  /** Rows whose label is rendered disabled (e.g. archived in pickers, already-granted). */
  isRowDisabled?: (node: DepartmentTreeNode) => boolean
  /** Scroll to the current navigation node again after an external locate action. */
  revealKey?: number
  className?: string
  emptyHint?: ReactNode
  /** Drive scrollTop from wheel deltas. Needed when nested in a Radix Popover/
   *  Dialog whose react-remove-scroll preventDefaults native wheel scrolling. */
  wheelScrollFix?: boolean
  /** Stable hook for UI smoke scripts on the tree container. */
  testId?: string
}

interface RowProps {
  node: DepartmentTreeNode
  depth: number
  searchMode: boolean
  props: LazyDepartmentTreeProps
}

function Row({ node, depth, searchMode, props }: RowProps) {
  const { controller, variant, selectedDeptId, onSelect, renderRowPrefix, renderRowSuffix, isRowDisabled } =
    props
  const { t } = useTranslation()
  const { multiTenantEnabled } = useContext(locationContext).appConfig

  // Children + expand state differ between browse (normalized, lazy) and search
  // (the backend's pruned tree, rendered fully expanded).
  const childNodes: DepartmentTreeNode[] = searchMode
    ? node.children ?? []
    : (controller.getChildIds(node.id) ?? [])
        .map((id) => controller.getNode(id))
        .filter((n): n is DepartmentTreeNode => !!n)
  const isExpanded = searchMode ? true : controller.expanded.has(node.id)
  const isLoading = controller.loadingIds.has(node.id)
  const isSelected = !!selectedDeptId && node.dept_id === selectedDeptId
  const isArchived = node.status === "archived"
  const disabled = isRowDisabled?.(node) ?? false
  const gutterWidth = depth * TREE_INDENT_PER_LEVEL
  const name = departmentDisplayName(node, t("bs:department.defaultOrganization"))
  const label = isArchived ? `${name} ${t("bs:department.archivedTag")}` : name
  const rowSuffix = renderRowSuffix?.(node)
  const children = childNodes.map((child) => (
    <Row key={child.id} node={child} depth={depth + 1} searchMode={searchMode} props={props} />
  ))

  const pendingChildren = !searchMode && isExpanded && isLoading && !children.length

  if (variant === "navigation") {
    const failed = !searchMode && controller.hasLayerError(node.id)
    const canExpand = !searchMode && node.has_children &&
      (controller.getChildIds(node.id)?.length !== 0 || failed || isLoading)
    return (
      <TreeNavigationNode
        name={label}
        depth={depth}
        loading={pendingChildren}
        testId="dept-tree-row"
        current={isSelected}
        disabled={disabled}
        hideLeafArrow
        icon={<Outlined.City />}
        marker={multiTenantEnabled && node.is_tenant_root && <Tag size="small" color="brand">{t("bs:tenant.mountedTag")}</Tag>}
        disclosure={canExpand ? {
          expanded: isExpanded,
          label: t(isExpanded ? "bs:organization.collapseDepartment" : "bs:organization.expandDepartment", { name }),
          onToggle: () => controller.toggle(node),
        } : undefined}
        onSelect={onSelect ? () => onSelect(node) : undefined}
        actions={rowSuffix}
      >
        {children}
        {failed && !isLoading && <DepartmentTreeRetry controller={controller} parentId={node.id} depth={depth + 1} />}
      </TreeNavigationNode>
    )
  }

  return (
    <div>
      <div
        data-depth={depth}
        data-testid="dept-tree-row"
        className={cn(
          "group flex items-center rounded-md py-1.5 pl-1.5 pr-2 text-sm hover:bg-accent",
          onSelect && !disabled && "cursor-pointer",
          isSelected && "bg-accent font-medium",
          (isArchived || disabled) && "opacity-50",
          node.matched && "bg-primary/5"
        )}
        onClick={() => !disabled && onSelect?.(node)}
      >
        <div className="relative shrink-0 self-stretch" style={{ width: gutterWidth }} aria-hidden>
          {depth > 0 && (
            <span className="pointer-events-none absolute bottom-1 right-0 top-1 w-px bg-border" aria-hidden />
          )}
        </div>
        {/* Expand / collapse — driven by has_children, not by loaded children. */}
        <span
          className="mr-1 flex h-4 w-4 shrink-0 items-center justify-center"
          onClick={(e) => {
            e.stopPropagation()
            if (!searchMode && node.has_children) controller.toggle(node)
          }}
        >
          {node.has_children ? (
            isExpanded ? (
              <Outlined.Down className="h-3.5 w-3.5 text-muted-foreground" />
            ) : (
              <Outlined.Right className="h-3.5 w-3.5 text-muted-foreground" />
            )
          ) : (
            <span className="block h-3.5 w-3.5" aria-hidden />
          )}
        </span>
        {renderRowPrefix?.(node)}
        <Outlined.City
          className={cn(
            "mr-1.5 h-4 w-4 shrink-0",
            node.is_tenant_root ? "text-primary" : "text-muted-foreground"
          )}
        />
        <span className="flex-1 truncate">
          {label}
        </span>
        {rowSuffix}
      </div>
      {pendingChildren && <TreeNavigationLoading as="div" depth={depth + 1} />}
      {node.has_children && isExpanded && children.length > 0 && <div>{children}</div>}
    </div>
  )
}

interface DepartmentTreeRetryProps {
  controller: LazyTreeController
  parentId: number | null
  depth?: number
}

function DepartmentTreeRetry({ controller, parentId, depth }: DepartmentTreeRetryProps) {
  const { t } = useTranslation()
  return (
    <TreeNavigationStatus depth={depth}>
      <span>{t("bs:organization.treeLoadFailed")}</span>
      <Button variant="text" onClick={() => controller.retryLayer(parentId)}>{t("bs:organization.retry")}</Button>
    </TreeNavigationStatus>
  )
}

export function LazyDepartmentTree(props: LazyDepartmentTreeProps) {
  const { controller, variant, revealKey, showSearch = true, searchPlaceholder, className, emptyHint, wheelScrollFix, testId } = props
  const { t } = useTranslation()

  const browseRoots = useMemo(
    () =>
      controller.rootIds
        .map((id) => controller.getNode(id))
        .filter((n): n is DepartmentTreeNode => !!n),
    [controller.rootIds, controller]
  )

  const searchMode = controller.searchMode
  const roots = searchMode ? controller.searchRoots : browseRoots
  const busy = searchMode ? controller.searching : controller.initialLoading
  const pendingRoots = busy && !roots.length
  const rows = roots.map((node) => (
    <Row key={node.id} node={node} depth={0} searchMode={searchMode} props={props} />
  ))
  const searchStatus = controller.searchTooLong || controller.searchFailed
    ? <SubjectSearchStatus tooLong={controller.searchTooLong} failed={controller.searchFailed} onRetry={controller.retrySearch} />
    : null
  const handleWheel = wheelScrollFix ? (event: WheelEvent<HTMLElement>) => {
    event.currentTarget.scrollTop += event.deltaY
  } : undefined

  return (
    <div className={cn("flex flex-1 flex-col overflow-hidden", className)} data-testid={testId}>
      {showSearch && (
        <SearchInput placeholder={searchPlaceholder ?? t("bs:subjectSearch.departmentPlaceholder")} {...controller.searchInputProps} className="mb-2 shrink-0" />
      )}
      <TreeNavigationLoadingScope label={t("bs:bench.loading")} initialLoading={busy} page={variant === "navigation" && !searchMode}>
        {variant === "navigation" ? (
          <TreeNavigation size="medium" showLine revealKey={revealKey} aria-label={t("bs:department.tree")} className="min-h-0 flex-1" onWheel={handleWheel}>
            <TreeNavigationList loading={pendingRoots} expandedRoot={!searchMode}>
              {searchStatus && <TreeNavigationStatus>{searchStatus}</TreeNavigationStatus>}
              {!searchStatus && rows}
              {!busy && !searchMode && controller.hasLayerError(null) && <DepartmentTreeRetry controller={controller} parentId={null} />}
              {!searchStatus && !busy && roots.length === 0 && (searchMode || !controller.hasLayerError(null)) && (
                <TreeNavigationStatus>{emptyHint ?? t("bs:department.noResult")}</TreeNavigationStatus>
              )}
              {!searchStatus && searchMode && controller.truncated && <TreeNavigationStatus>{t("bs:department.searchTruncated")}</TreeNavigationStatus>}
            </TreeNavigationList>
          </TreeNavigation>
        ) : (
          <div className="flex-1 overflow-y-auto [--tree-indent:22px] [--tree-row-height:2rem]" onWheel={handleWheel}>
            {searchStatus ?? (pendingRoots ? <TreeNavigationLoading as="div" /> : roots.length === 0 ? (
              <div className="py-6 text-center text-sm text-muted-foreground">
                {emptyHint ?? t("bs:department.noResult")}
              </div>
            ) : rows)}
            {searchMode && controller.truncated && (
              <div className="px-2 py-1.5 text-center text-xs text-muted-foreground">
                {t("bs:department.searchTruncated")}
              </div>
            )}
          </div>
        )}
      </TreeNavigationLoadingScope>
    </div>
  )
}
