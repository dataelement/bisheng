import type { ComponentProps } from "react";
import { Item as MenuItem } from "@radix-ui/react-dropdown-menu";
import { Outlined } from "bisheng-icons";
import { Button } from "@bisheng/ui";
import { useLocalize } from "~/hooks";
import { selectVisibleKnowledgeSpace } from "~/hooks/visibleKnowledgeAccess";
import { useScrollRevealRef } from "~/hooks/useScrollRevealRef";
import { ComposerMenuText } from "~/components/ui/ComposerMenuText";
import { DropdownMenuItem } from "~/components/ui/DropdownMenu";
import type { KnowledgeItem } from "./knowledgeTypes";

export interface KnowledgePickerSelectionProps {
  value: KnowledgeItem[];
  onChange: (value: KnowledgeItem[]) => void;
}

interface KnowledgePickerDialogProps extends KnowledgePickerSelectionProps {
  keyword: string;
  onKeywordChange: (keyword: string) => void;
  spaces: Array<{ id: string | number; name: string; description?: string | null }>;
  isFetching: boolean;
  isError: boolean;
  onRetry: () => void;
  hasMore?: boolean;
  onLoadMore?: () => void;
}

const MAX_SELECTED = 50;

function PickerAction({ onAction, ...props }: ComponentProps<typeof Button> & {
  onAction: () => void;
}) {
  // Register the button with the menu's keyboard navigation while keeping its button styles.
  return (
    <MenuItem asChild disabled={props.disabled || props.loading} onSelect={(event) => {
      event.preventDefault();
      onAction();
    }}>
      <Button {...props} type="button" data-knowledge-action />
    </MenuItem>
  );
}

export function KnowledgePickerDialog({
  value,
  onChange,
  keyword,
  onKeywordChange,
  spaces,
  isFetching,
  isError,
  onRetry,
  hasMore,
  onLoadMore,
}: KnowledgePickerDialogProps) {
  const localize = useLocalize();
  const listRef = useScrollRevealRef<HTMLDivElement>();
  const selectedIds = new Set(value.filter((item) => item.type === "space").map((item) => String(item.id)));
  const limitReached = selectedIds.size >= MAX_SELECTED;
  const searchLabel = localize("dshChat.searchKnowledge");

  const handleToggle = (space: KnowledgePickerDialogProps["spaces"][number]) => {
    const id = String(space.id);
    if (selectedIds.has(id)) {
      onChange(value.filter((item) => item.type !== "space" || String(item.id) !== id));
    } else if (!limitReached) {
      onChange([...value, selectVisibleKnowledgeSpace(space)]);
    }
  };

  const search = (
    <input
      type="text"
      role="searchbox"
      data-composer-picker-search
      className="dsh-command-picker-search"
      value={keyword}
      onChange={(event) => onKeywordChange(event.target.value)}
      placeholder={searchLabel}
      aria-label={searchLabel}
    />
  );
  const loadMore = hasMore && !isError && (
    <PickerAction color="default" variant="outlined" loading={isFetching} onAction={() => onLoadMore?.()}>
      {localize("dshChat.loadMoreKnowledge")}
    </PickerAction>
  );
  const list = (
    <div
      ref={listRef}
      className="dsh-command-picker-list scrollbar-on-scroll"
      aria-busy={isFetching}
      onScroll={(event) => {
        const { scrollHeight, scrollTop, clientHeight } = event.currentTarget;
        if (
          hasMore &&
          !isFetching &&
          scrollHeight - scrollTop <= clientHeight + 16
        )
          onLoadMore?.();
      }}
    >
      {isError ? (
        <div
          role="alert"
          className="flex h-full min-h-24 flex-col items-center justify-center gap-3 py-4 text-text-3"
        >
          <span>{localize("dshChat.knowledgeLoadError")}</span>
          <PickerAction color="default" variant="outlined" onAction={onRetry}>
            {localize("dshChat.retryKnowledge")}
          </PickerAction>
        </div>
      ) : isFetching && spaces.length === 0 ? (
        <p role="status" className="grid h-full min-h-24 place-items-center px-2 text-center text-text-3">
          {localize("dshChat.loadingKnowledge")}
        </p>
      ) : spaces.length === 0 && !hasMore ? (
        <p role="status" className="grid h-full min-h-24 place-items-center px-2 text-center text-text-3">
          {localize(keyword.trim() ? "dshChat.noKnowledgeMatch" : "dshChat.noKnowledge")}
        </p>
      ) : (
        <div>
          {spaces
            .filter((item) => item.id != null && String(item.id) !== "")
            .map((item) => {
              const id = String(item.id);
              const checked = selectedIds.has(id);
              const description = typeof item.description === "string" ? item.description.trim() || undefined : undefined;
              return (
                <DropdownMenuItem
                  key={id}
                  className="dsh-command-picker-row"
                  role="menuitemcheckbox"
                  aria-label={item.name}
                  aria-description={description}
                  aria-checked={checked}
                  disabled={!checked && limitReached}
                  onSelect={(event) => {
                    event.preventDefault();
                    handleToggle(item);
                  }}
                >
                  <ComposerMenuText name={item.name} description={description} showNameTitle />
                  <span className="dsh-command-picker-check" aria-hidden>
                    {checked && <Outlined.Check size={14} />}
                  </span>
                </DropdownMenuItem>
              );
            })}
        </div>
      )}
      {isFetching && spaces.length > 0 && (
        <p role="status" className="py-3 text-center text-text-3">
          {localize("dshChat.loadingKnowledge")}
        </p>
      )}
      {loadMore}
    </div>
  );
  return (
    <div className="dsh-command-picker">
      {search}
      {limitReached && <p role="status" className="px-2 text-body-sm text-text-3">{localize("dshChat.knowledgeLimit")}</p>}
      {list}
    </div>
  );
}
