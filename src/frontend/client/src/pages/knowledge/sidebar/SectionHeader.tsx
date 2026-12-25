import { Outlined } from "bisheng-icons";
import { Dropdown, DropdownGroup, DropdownItem } from "@bisheng/ui";

interface SortOption {
    value: string;
    label: string;
}

interface SectionHeaderProps {
    title: string;
    collapsed: boolean;
    onToggle: () => void;
    /** Currently-selected sort field value. */
    sortValue: string;
    /** Available sort fields rendered in the sort dropdown. */
    sortOptions: SortOption[];
    /** Heading shown above the sort options (e.g. "排序字段"). */
    sortFieldLabel: string;
    onSortChange: (value: string) => void;
    /** When provided, renders a "+" button before the sort icon (e.g. create space on "我创建的"). */
    onAdd?: () => void;
    addLabel?: string;
    /** When provided, renders a knowledge-square entry icon in the right group. */
    onSquare?: () => void;
    squareLabel?: string;
    /** Drawer dropdown styling; otherwise the mobile full-page list styling (larger title/padding). */
    compact: boolean;
}

export function SectionHeader({
    title,
    collapsed,
    onToggle,
    sortValue,
    sortOptions,
    sortFieldLabel,
    onSortChange,
    onAdd,
    addLabel,
    onSquare,
    squareLabel,
    compact,
}: SectionHeaderProps) {
    // Right-side icon button (+ / square / sort): the full-page list has a larger hit area.
    const rightIconBtn = compact
        ? "flex size-5 items-center justify-center rounded text-text-1 outline-none"
        : "flex size-6 items-center justify-center rounded text-text-1 outline-none active:bg-fill-2";
    return (
        // The whole row is the toggle target; right-side icons stop propagation.
        <div
            role="button"
            tabIndex={0}
            onClick={onToggle}
            onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onToggle();
                }
            }}
            /* sticky top-0 + left-0 + width 100cqi:
               • width: 100cqi sizes the header to the scroll container's full visible inline
                 size (the scroll container has NO horizontal padding — items get their 12px
                 left/right gutter from their own list's px-3 instead). So the header spans
                 the panel edge-to-edge, fully covering items that scroll underneath with no
                 left/right peek-through.
               • top-0 keeps the header pinned to the viewport top during vertical scroll.
               • left-0 keeps the header pinned to the viewport left during horizontal scroll.
                 Because the scroll container has no padding, the sticky offset reference is
                 the true edge, so the header does NOT shift on horizontal scroll.
               • Inner px-4 (16px) aligns the title text with the items' left gutter. */
            className={
                compact
                    ? "group sticky top-0 left-0 z-[2] mb-2 flex h-[38px] w-[100cqi] cursor-pointer items-center justify-between bg-[#FBFBFB] px-4"
                    // bg-white, not transparent: the header is sticky, so it still has to mask the
                    // cards scrolling under it — it just matches the page instead of tinting a band.
                    : "group sticky top-0 left-0 z-[2] flex w-[100cqi] cursor-pointer items-center justify-between bg-white px-5 py-2"
            }
        >
            <div
                className={
                    compact
                        ? "flex h-full items-center gap-1 text-[14px] text-text-3"
                        : "flex items-center gap-1 text-[14px] leading-5 text-text-1"
                }
            >
                <span>{title}</span>
                {/* Collapse arrow: placed after the title, always visible. */}
                <Outlined.Down
                    className={`size-4 transition-transform ${collapsed ? "-rotate-90" : ""}`}
                />
            </div>
            <div className={compact ? "flex items-center gap-3" : "flex items-center gap-2"}>
                {onAdd && (
                    <button
                        onClick={(e) => {
                            e.stopPropagation();
                            onAdd();
                        }}
                        title={addLabel}
                        aria-label={addLabel}
                        className={rightIconBtn}
                    >
                        <Outlined.Plus className="size-4" />
                    </button>
                )}
                {/* Knowledge-square entry. Placed before the sort icon per design. */}
                {onSquare && (
                    <button
                        onClick={(e) => {
                            e.stopPropagation();
                            onSquare();
                        }}
                        title={squareLabel}
                        aria-label={squareLabel}
                        className={rightIconBtn}
                    >
                        <Outlined.BlocksAndArrows className="size-4" />
                    </button>
                )}
                {/* Sort field dropdown — opens a menu of sort options with the
                    currently-selected one checked. The menu is portaled, but React events
                    still bubble to the row's onClick/onKeyDown toggle — stop both here. */}
                <span
                    className="contents"
                    onClick={(e) => e.stopPropagation()}
                    onKeyDown={(e) => e.stopPropagation()}
                >
                    <Dropdown
                        align="end"
                        menu={
                            <DropdownGroup label={sortFieldLabel}>
                                {sortOptions.map((opt) => (
                                    <DropdownItem
                                        key={opt.value}
                                        checked={opt.value === sortValue}
                                        onSelect={() => onSortChange(opt.value)}
                                    >
                                        {opt.label}
                                    </DropdownItem>
                                ))}
                            </DropdownGroup>
                        }
                    >
                        <button
                            title={sortFieldLabel}
                            aria-label={sortFieldLabel}
                            className={`${rightIconBtn} data-[state=open]:bg-fill-2`}
                        >
                            <Outlined.Sort className="size-4" />
                        </button>
                    </Dropdown>
                </span>
            </div>
        </div>
    );
}
