import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { SearchInput, Tag } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useTranslation } from "react-i18next";
import { useSubjectSearch } from "@/components/bs-comp/selectComponent/useSubjectSearch";
import { SubjectSearchStatus } from "@/components/bs-comp/selectComponent/SubjectSearchStatus";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/bs-ui/popover";
import {
  searchOrganizationApi,
  type OrganizationDepartmentResult,
  type OrganizationMemberResult,
} from "@/controllers/API/organization";
import { cname } from "@/components/bs-ui/utils";
import { showApiError } from "@/controllers/request";

interface OrganizationSearchPanelProps {
  includeArchived: boolean;
  preferredDepartmentId?: number;
  onSelectDepartment: (result: OrganizationDepartmentResult) => Promise<void>;
  onSelectMember: (result: OrganizationMemberResult) => Promise<void>;
  children: ReactNode;
}

// The 300ms debounce plus the 300ms the Loading spec allows before a spinner appears.
const SPINNER_DELAY_MS = 600;
const MEMBER_PREVIEW_LIMIT = 5;

type ResultOption = { key: string; content: ReactNode; className?: string; run: () => void };

function MatchedName({ name, keyword }: { name: string; keyword: string }) {
  const index = name.toLocaleLowerCase().indexOf(keyword.toLocaleLowerCase());
  if (index < 0) return <>{name}</>;
  return (
    <>
      {name.slice(0, index)}
      <span className="font-medium text-blue-500">
        {name.slice(index, index + keyword.length)}
      </span>
      {name.slice(index + keyword.length)}
    </>
  );
}

export function OrganizationSearchPanel({
  includeArchived,
  preferredDepartmentId,
  onSelectDepartment,
  onSelectMember,
  children,
}: OrganizationSearchPanelProps) {
  const { t } = useTranslation();
  const listId = useId();
  const anchorRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [locating, setLocating] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [highlighted, setHighlighted] = useState(0);
  const [membersExpanded, setMembersExpanded] = useState(false);
  const [showSpinner, setShowSpinner] = useState(false);
  const scopeKey = `${includeArchived}:${preferredDepartmentId ?? ""}`;
  const members = useSubjectSearch<OrganizationMemberResult>({
    emptyByDefault: true,
    retainRowsOnAppend: true,
    retainRowsOnSearch: true,
    scopeKey,
    fetchPage: (keyword, page, signal) =>
      searchOrganizationApi<OrganizationMemberResult>(
        {
          keyword,
          page,
          kind: "members",
          include_archived: includeArchived,
          preferred_department_id: preferredDepartmentId,
        },
        signal
      ),
  });
  const departments = useSubjectSearch<OrganizationDepartmentResult>({
    emptyByDefault: true,
    retainRowsOnAppend: true,
    retainRowsOnSearch: true,
    scopeKey,
    fetchPage: (keyword, page, signal) =>
      searchOrganizationApi<OrganizationDepartmentResult>(
        {
          keyword,
          page,
          kind: "departments",
          include_archived: includeArchived,
        },
        signal
      ),
  });
  const searches = [members, departments];
  const busy = locating || members.loading || departments.loading;
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(() => setShowSpinner(true), SPINNER_DELAY_MS);
    return () => {
      clearTimeout(timer);
      setShowSpinner(false);
    };
  }, [busy]);
  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [members.resultKeyword]);

  const resetView = () => {
    setDismissed(false);
    setHighlighted(0);
    setMembersExpanded(false);
  };
  const clear = () => {
    searches.forEach((search) => search.changeKeyword(""));
    resetView();
  };
  const handleSelect = async (select: () => Promise<void>) => {
    if (locating) return;
    setLocating(true);
    try {
      await select();
      clear();
    } catch (error) {
      showApiError(error);
    } finally {
      setLocating(false);
    }
  };

  const loadMoreOption = (search: typeof members | typeof departments, key: string): ResultOption[] =>
    search.resultKeyword === search.normalized && search.rows.length < search.total
      ? [
          {
            key,
            className: "flex items-center justify-center gap-2 text-text-3",
            content: (
              <>
                {search.loadingMore && <LoadingState size="inline" />}
                {t(search.loadMoreFailed ? "bs:organization.retry" : "bs:organization.loadMore")}
              </>
            ),
            run: search.loadMoreFailed ? search.retry : search.loadMore,
          },
        ]
      : [];
  // Reserve room for department matches without fetching a second page on expand.
  const collapsed =
    !membersExpanded && departments.rows.length > 0 && members.rows.length > MEMBER_PREVIEW_LIMIT;
  const visibleMembers = collapsed ? members.rows.slice(0, MEMBER_PREVIEW_LIMIT) : members.rows;
  const memberOptions: ResultOption[] = [
    ...visibleMembers.map((row) => {
      const departmentLabel = [
        row.department.name,
        !row.is_primary && t("bs:organization.secondarySuffix"),
        row.department.status === "archived" && t("bs:department.archivedTag"),
      ]
        .filter(Boolean)
        .join("");
      return {
        key: `member-${row.user_id}`,
        className: "flex flex-col gap-0.5",
        run: () => void handleSelect(() => onSelectMember(row)),
        content: (
          <>
            <span className="flex items-center gap-1">
              <span
                className="truncate"
                // Without an account, the user ID is the only way to tell namesakes apart.
                title={row.person_id ? row.user_name : `${row.user_name} (${row.user_id})`}
              >
                <MatchedName name={row.user_name} keyword={members.resultKeyword} />
              </span>
              {!row.enabled && (
                <Tag size="small" className="shrink-0" color="default">
                  {t("bs:department.disabled")}
                </Tag>
              )}
              <span
                className="ml-auto max-w-[45%] shrink-0 truncate pl-2 text-right text-body-sm text-text-2"
                title={row.department.path}
              >
                {departmentLabel}
              </span>
            </span>
            <span className="flex items-center gap-2 text-caption text-text-2">
              {row.person_id ? (
                <>
                  <span className="shrink-0">{t("bs:accountIdentity.account")}</span>
                  <span className="truncate" title={row.person_id}>
                    <MatchedName name={row.person_id} keyword={members.resultKeyword} />
                  </span>
                </>
              ) : (
                <span className="text-text-3">{t("bs:accountIdentity.noAccount")}</span>
              )}
            </span>
          </>
        ),
      };
    }),
  ];
  if (collapsed) {
    memberOptions.push({
      key: "members-expand",
      className: "flex items-center gap-2 text-body-sm text-text-2",
      content: (
        <>
          {members.rows.length < members.total
            ? t("bs:organization.loadMore")
            : t("bs:organization.expandMembers", { count: members.rows.length - MEMBER_PREVIEW_LIMIT })}
          <Outlined.Down size={14} aria-hidden />
        </>
      ),
      run: () => setMembersExpanded(true),
    });
  } else {
    memberOptions.push(...loadMoreOption(members, "members-more"));
  }
  const departmentOptions: ResultOption[] = [
    ...departments.rows.map((row) => ({
      key: `department-${row.id}`,
      className: "flex items-center justify-between gap-3",
      run: () => void handleSelect(() => onSelectDepartment(row)),
      content: (
        <>
          <span className="truncate" title={row.name}>
            <MatchedName name={row.name} keyword={departments.resultKeyword} />
            {row.status === "archived" && t("bs:department.archivedTag")}
          </span>
          <span className="max-w-[45%] shrink-0 truncate text-right text-body-sm text-text-2" title={row.parent_path}>
            {row.parent_path}
          </span>
        </>
      ),
    })),
    ...loadMoreOption(departments, "departments-more"),
  ];
  const groups = [
    {
      label: t("bs:organization.members"),
      total: members.total,
      context: t("bs:organization.memberDepartment"),
      options: memberOptions,
      offset: 0,
    },
    {
      label: t("bs:organization.departments"),
      total: departments.total,
      context: t("bs:department.parentDept"),
      options: departmentOptions,
      offset: memberOptions.length,
    },
  ].filter((group) => group.options.length > 0);
  const options = [...memberOptions, ...departmentOptions];
  const activeIndex = Math.min(highlighted, options.length - 1);
  const optionId = (index: number) => `${listId}-${index}`;

  const failedSearches = searches.filter((search) => search.failed);
  // Open once both groups have answered, so a late group never pushes the other one down.
  const ready = searches.every((search) => search.resultKeyword || search.failed || search.tooLong);
  const open = !!members.normalized && ready && !dismissed;
  // Retained rows belong to the previous keyword; Enter must not act on them.
  const settled = searches.every(
    (search) => !search.loading && (search.failed || search.resultKeyword === search.normalized)
  );

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing || locating) return;
    if (event.key === "Escape") {
      clear();
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        setDismissed(false);
        return;
      }
      if (!options.length) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = Math.max(0, Math.min(activeIndex + step, options.length - 1));
      setHighlighted(next);
      document.getElementById(optionId(next))?.scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter" && open && settled) {
      options[activeIndex]?.run();
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Popover open={open} onOpenChange={(next) => !next && setDismissed(true)}>
        <PopoverAnchor asChild>
          <div ref={anchorRef} className="mb-3">
            <SearchInput
              {...members.inputProps}
              role="combobox"
              aria-autocomplete="list"
              aria-expanded={open}
              aria-controls={open ? listId : undefined}
              aria-activedescendant={open && activeIndex >= 0 ? optionId(activeIndex) : undefined}
              placeholder={t("bs:organization.searchPlaceholder")}
              aria-label={t("bs:organization.searchPlaceholder")}
              clearLabel={t("bs:organization.clearSearch")}
              readOnly={locating}
              suffix={showSpinner ? <LoadingState size="inline" /> : undefined}
              className="w-full"
              onClick={() => setDismissed(false)}
              onChange={(event) => {
                searches.forEach((search) => search.inputProps.onChange(event));
                resetView();
              }}
              onCompositionStart={() =>
                searches.forEach((search) => search.inputProps.onCompositionStart())
              }
              onCompositionEnd={(event) =>
                searches.forEach((search) => search.inputProps.onCompositionEnd(event))
              }
              onPaste={(event) => {
                searches.forEach((search) => search.inputProps.onPaste(event));
                resetView();
              }}
              onKeyDown={handleKeyDown}
            />
          </div>
        </PopoverAnchor>
        {/* Unmount with `open`: an exit animation would show the panel emptying out. */}
        {open && (
          <PopoverContent
            ref={listRef}
            align="start"
            aria-label={t("bs:organization.searchPlaceholder")}
            aria-busy={busy}
            className="z-popover max-h-[min(468px,var(--radix-popover-content-available-height))] w-[376px] max-w-[var(--radix-popover-content-available-width)] overscroll-contain rounded-xl border-0 bg-bg-page p-1.5 text-text-1 shadow-popup dark:border dark:border-border-base"
            onOpenAutoFocus={(event) => event.preventDefault()}
            onCloseAutoFocus={(event) => event.preventDefault()}
            onEscapeKeyDown={(event) => event.preventDefault()}
            onInteractOutside={(event) => {
              if (anchorRef.current?.contains(event.target as Node)) event.preventDefault();
            }}
            // Keep the caret in the search box while clicking results.
            onMouseDown={(event) => event.preventDefault()}
          >
            <div id={listId} role="listbox" className="space-y-3 text-control" aria-label={t("bs:organization.searchPlaceholder")}>
              {groups.map((group) => (
                <div
                  key={group.label}
                  role="group"
                  aria-label={group.label}
                  className="space-y-1"
                >
                  <p aria-hidden className="flex select-none justify-between px-1.5 py-1 text-caption text-text-2">
                    <span className="font-semibold">
                      {t("bs:organization.resultGroup", { label: group.label, count: group.total })}
                    </span>
                    <span>{group.context}</span>
                  </p>
                  {group.options.map((option, position) => {
                    const index = group.offset + position;
                    return (
                      <div
                        key={option.key}
                        id={optionId(index)}
                        role="option"
                        aria-selected={index === activeIndex}
                        aria-disabled={locating}
                        onMouseMove={() => setHighlighted(index)}
                        onClick={option.run}
                        className={cname(
                          "min-h-8 cursor-pointer select-none rounded-md px-1.5 py-[5px]",
                          index === activeIndex && "bg-fill-2",
                          locating && "cursor-wait",
                          option.className
                        )}
                      >
                        {option.content}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
            {members.tooLong || failedSearches.length > 0 ? (
              <SubjectSearchStatus
                tooLong={members.tooLong}
                failed
                onRetry={() => failedSearches.forEach((search) => search.retry())}
              />
            ) : (
              options.length === 0 && (
                <p role="status" className="py-4 text-center text-control text-text-3">
                  {t("bs:organization.noResults")}
                </p>
              )
            )}
          </PopoverContent>
        )}
      </Popover>
      {children}
    </div>
  );
}
