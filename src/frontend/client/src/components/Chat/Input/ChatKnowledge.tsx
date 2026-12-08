import { Tooltip as SharedTooltip, TooltipProvider as SharedTooltipProvider } from "@bisheng/ui";
import {} from "lucide-react";
import { Outlined } from "bisheng-icons";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "~/components/ui";

import { BsConfig } from "~/types/chat";
import { useLocalize, useMediaQuery } from "~/hooks";
import { useToastContext } from "~/Providers";
import { cn } from "~/utils";

import { useVisibleKnowledgeSpaces } from "~/hooks/useVisibleKnowledgeSpaces";
import { KnowledgeListPanel } from "./KnowledgeListPanel";
import { SkillMenuEntries, SkillUploadHost } from "~/components/Skills/SkillMenuEntries";
import { SkillMenuPanel } from "~/components/Skills/SkillMenuPanel";
import type { TaskModeSkill } from "~/store/linsight";
import type { KnowledgeItem, KnowledgeType } from "./knowledgeTypes";

export type { KnowledgeItem, KnowledgeType } from "./knowledgeTypes";

// --- Hooks ---
function useDebounce<T>(value: T, delay: number): T {
  const [debouncedValue, setDebouncedValue] = useState<T>(value);
  useEffect(() => {
    const handler = setTimeout(() => setDebouncedValue(value), delay);
    return () => clearTimeout(handler);
  }, [value, delay]);
  return debouncedValue;
}

/** Cap for the mobile popup / drill panels (further clamped to whatever space
 *  the viewport actually offers — see mobileDrillMaxH). */
const MAX_SUB_HEIGHT = 256;
/** Cap for the desktop 知识空间 panel. Its own value: the skill / org panels sit
 *  at 440, this one stays shorter so it still opens downward more often. */
const KNOWLEDGE_PANEL_MAX_H = 320;
const BOTTOM_GAP = 8;
/** Distance from the chat input box's outer edge to its toolbar: the box's
 *  `p-3` (12px) plus its 1px border (AiChatInput / TaskModeInput shell). */
const INPUT_INNER_INSET = 13;
/** 移动端：碰撞检测余量；底部勿过大，否则 flip/shift 会把整块菜单顶到视口上方导致裁切 */
const MOBILE_MENU_COLLISION = {
  top: 56,
  bottom: 28,
  left: 12,
  right: 12,
} as const;

// --- main ---
export const ChatKnowledge = ({
  variant = "plus",
  disabled,
  value = [],
  onChange,
  showKnowledgeSelection = true,
  showFileUpload = false,
  fileUploadDisabled = false,
  onFileUploadClick,
  onFolderUploadClick,
  showTaskModeEntry = false,
  onEnterTaskMode,
  selectedSkills = [],
  onSkillsChange,
  taskModeActive = false,
  compact = false,
}: {
  /** Controls the trigger button and which menu sections render:
   *  - 'plus'      → "+" trigger; file-upload + task-mode (+ optional add-skill) sections.
   *  - 'knowledge' → pill trigger; knowledge-space list only. */
  variant?: "plus" | "knowledge";
  config?: BsConfig;
  disabled: boolean;
  value: KnowledgeItem[];
  onChange: (val: KnowledgeItem[]) => void;
  /** Enable knowledge setup in the plus menu on new-conversation surfaces. */
  showKnowledgeSelection?: boolean;
  /** Open the Chat space picker as a searchable confirmation dialog. */
  spaceDialog?: boolean;
  /** Render file upload at the top of the menu. */
  showFileUpload?: boolean;
  fileUploadDisabled?: boolean;
  onFileUploadClick?: () => void;
  /** Render an "上传文件夹" entry below it. Task mode only — omit to hide it. */
  onFolderUploadClick?: () => void;
  /** F035 (PRD §4.1.3): render the "任务模式" entry as a separate group at the
   *  bottom of the "+" menu. Daily chat → navigates to /linsight; routing is
   *  delegated to the caller so this component stays route-free. */
  showTaskModeEntry?: boolean;
  onEnterTaskMode?: () => void;
  /** Checked skills in the + menu. */
  selectedSkills?: TaskModeSkill[];
  onSkillsChange?: (skills: TaskModeSkill[]) => void;
  /** When already in task mode, show the entry checked (toggle indicator). */
  taskModeActive?: boolean;
  /** Toolbar out of room (see useContainerCompact): collapse label to icon. */
  compact?: boolean;
}) => {
  const localize = useLocalize();
  const MAX_KB_PER_TYPE = 50;
  const { showToast } = useToastContext();

  // checked data
  const selectedKnowledgeSpaces = useMemo(() => value.filter((item) => item.type === "space"), [value]);

  // search page
  const [spaceKeyword, setSpaceKeyword] = useState("");
  const debouncedSpaceKeyword = useDebounce(spaceKeyword, 300);
  const [rootOpen, setRootOpen] = useState(false);
  const { spaces, isFetching: spaceFetching, isError: spaceError, retry: retrySpaces,
    hasMore: hasMoreSpaces, loadMore: loadMoreSpaces } = useVisibleKnowledgeSpaces({
    enabled: rootOpen && variant === "knowledge",
    keyword: debouncedSpaceKeyword,
  });

  // checked data — compare with String() on both sides (API returns numeric
  // ids, but the atom type + default-seeding use strings).
  const handleToggle = (item: any, type: KnowledgeType) => {
    const itemKey = String(item.id);
    const exists = value.some((i) => String(i.id) === itemKey && i.type === type);

    if (exists) {
      const nextValue = value.filter((i) => !(String(i.id) === itemKey && i.type === type));
      onChange(nextValue);
    } else {
      const currentTypeCount = value.filter((i) => i.type === type).length;

      if (currentTypeCount >= MAX_KB_PER_TYPE) {
        showToast({ message: localize("com_chat_knowledge_toast_space_limit"), status: "warning" });
        return;
      }

      // Normalise id to string on insert to keep the atom invariant stable.
      const newItem: KnowledgeItem = { id: itemKey, name: item.name, type };
      onChange([newItem, ...value]);
    }
  };

  // 仅 <=576 走移动端下钻面板；577~768 保持桌面级联交互（右侧展开）
  const isMobile = useMediaQuery("(max-width: 576px)");
  const [mobilePanel, setMobilePanel] = useState<"root" | "skill">("root");
  const menuContentRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!showKnowledgeSelection) {
      setMobilePanel("root");
    }
  }, [showKnowledgeSelection]);

  const handleRootOpenChange = useCallback((open: boolean) => {
    setRootOpen(open);
    setMobilePanel("root");
  }, []);

  const triggerRef = useRef<HTMLButtonElement | null>(null);
  /** 第二层：高度取触发器上下可用空间的较小值，避免翻转到上方后仍按「很高」排版导致顶出屏幕 */
  const [mobileDrillMaxH, setMobileDrillMaxH] = useState<number | undefined>(undefined);
  const [mobileMenuSide, setMobileMenuSide] = useState<"top" | "bottom">("bottom");

  // A "tall list panel" needs the adaptive height cap on mobile: the knowledge
  // pill always shows the spaces list directly, and the "+" menu shows the skill
  // list once drilled into. The "+" root (short action items) does not.
  const mobileTallPanel = variant === "knowledge" || mobilePanel !== "root";

  useLayoutEffect(() => {
    if (!isMobile || !rootOpen || !mobileTallPanel) {
      setMobileDrillMaxH(undefined);
      setMobileMenuSide("bottom");
      return;
    }
    const run = () => {
      const el = triggerRef.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const padT = MOBILE_MENU_COLLISION.top;
      const padB = MOBILE_MENU_COLLISION.bottom;
      const above = r.top - padT;
      const below = window.innerHeight - r.bottom - padB;
      // Mobile adaptive strategy:
      // prefer opening downward when there is enough space;
      // otherwise open upward to avoid being clipped by the chat input area.
      const preferBottom = below >= 240 || below >= above;
      setMobileMenuSide(preferBottom ? "bottom" : "top");
      // Fixed cap, but
      // fall back to whatever space is actually available on the chosen side if
      // 256 wouldn't fit — keeps the popup from being clipped against the
      // viewport edge on smaller phones.
      const raw = (preferBottom ? below : above) - 8;
      // The unified skill panel lists skills plus two footer rows, so it gets the desktop cap.
      const heightCap = mobilePanel === "skill" ? 440 : MAX_SUB_HEIGHT;
      const capped = Math.min(heightCap, Math.max(80, Math.floor(raw)));
      setMobileDrillMaxH(capped);
    };
    run();
    const ro = new ResizeObserver(run);
    if (triggerRef.current) ro.observe(triggerRef.current);
    window.addEventListener("resize", run);
    window.addEventListener("scroll", run, true);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", run);
      window.removeEventListener("scroll", run, true);
    };
  }, [isMobile, rootOpen, mobileTallPanel, mobilePanel]);

  return (
    <SkillUploadHost>
      {(openSkillUpload) => (
        <DropdownMenu open={rootOpen} onOpenChange={handleRootOpenChange}>
          <SharedTooltipProvider delayDuration={50}>
            <SharedTooltip
              disabled={variant === "knowledge"}
              content={localize("com_knowledge_add_file")}
              side="bottom"
            >
              <DropdownMenuTrigger asChild disabled={disabled}>
                {variant === "knowledge" ? (
                  <button
                    ref={triggerRef}
                    type="button"
                    className={cn(
                      // `group` lets the chevron pick up the Radix-emitted
                      // `data-state` to mirror the Tools-select rotation.
                      "group flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2 text-[14px] font-normal text-text-2 outline-none transition-colors hover:bg-fill-1",
                      disabled && "opacity-50 cursor-not-allowed hover:bg-transparent",
                    )}
                    aria-label={localize("com_ui_knowledge_space")}
                  >
                    <div className="relative shrink-0">
                      {/* Icon is neutral by default (matches the + button) and
                        turns brand-blue once a space is selected. */}
                      <span
                        aria-hidden
                        className={cn(
                          "block size-4",
                          selectedKnowledgeSpaces.length > 0 ? "bg-blue-500" : "bg-[#4E5969]",
                        )}
                        style={{
                          WebkitMaskImage: `url(${__APP_ENV__.BASE_URL || ""}/assets/channel/book-one.svg)`,
                          maskImage: `url(${__APP_ENV__.BASE_URL || ""}/assets/channel/book-one.svg)`,
                          WebkitMaskRepeat: "no-repeat",
                          maskRepeat: "no-repeat",
                          WebkitMaskPosition: "center",
                          maskPosition: "center",
                          WebkitMaskSize: "contain",
                          maskSize: "contain",
                        }}
                      />
                    </div>
                    {/* Compact: collapse to icon + chevron only to save
                      horizontal space in the input toolbar. */}
                    {!compact && <span>{localize("com_ui_knowledge_space")}</span>}
                    <Outlined.Down
                      size={16}
                      className={cn(
                        "text-text-3 transition-transform duration-200",
                        rootOpen && "rotate-180",
                      )}
                    />
                  </button>
                ) : (
                  <button
                    ref={triggerRef}
                    type="button"
                    className={cn(
                      "flex h-8 w-8 items-center justify-center rounded-lg text-text-2 cursor-pointer hover:bg-fill-1 transition-colors outline-none",
                      disabled && "opacity-50 cursor-not-allowed",
                    )}
                    aria-label={localize("com_knowledge_add_file")}
                  >
                    <Outlined.Plus size={18} />
                  </button>
                )}
              </DropdownMenuTrigger>
            </SharedTooltip>
          </SharedTooltipProvider>

          <DropdownMenuContent
            ref={menuContentRef}
            align="start"
            // The "+" panel lines up with the INPUT BOX's left edge, not its own
            // trigger: the trigger sits INPUT_INNER_INSET in from that edge, so pull
            // the panel back by the same amount. The knowledge pill keeps trigger
            // alignment — it sits mid-toolbar, where the input edge means nothing.
            alignOffset={variant === "plus" ? -INPUT_INNER_INSET : undefined}
            side={isMobile ? mobileMenuSide : "bottom"}
            collisionPadding={isMobile ? MOBILE_MENU_COLLISION : BOTTOM_GAP}
            sticky={isMobile ? "partial" : undefined}
            onCloseAutoFocus={(e) => e.preventDefault()}
            className={cn(
              "flex flex-col gap-1 rounded-2xl border-0 shadow-[0_2px_16px_-2px_rgba(0,23,66,0.10)]",
              // variant-aware width/padding: the pill (knowledge) shows a list
              // directly, so it needs the wider list layout; the "+" menu stays
              // compact for its short action items. Bottom padding is 0 on the list
              // variant — the scroll list carries its own so rows can reach the edge.
              variant === "knowledge" ? "w-[240px] overflow-hidden pt-3 px-3 pb-0" : "w-[160px] p-3",
              // Mobile width override only applies to the knowledge variant — the
              // "+" menu shows short action items and matches the desktop 160px
              // width on phones too. (knowledge needs more room for search + list)
              // Mobile: any "tall" panel (knowledge, or the "+" menu drilled into
              // skill / org lists) needs the wider width; 160px is fine only for
              // the compact root of the "+" menu (short action items).
              isMobile && mobileTallPanel && "touch-mobile:w-[min(calc(100vw-24px),320px)]",
              // Any mobile list panel (knowledge popup, or the "+" menu drilled into
              // org / skill): replace `p-3` with `pt-3 px-3 pb-0` so the scroll list's
              // own bottom padding is the only gap under the last row.
              isMobile && mobileTallPanel && "touch-mobile:pt-3 touch-mobile:px-3 touch-mobile:pb-0",
              isMobile && mobileTallPanel && "touch-mobile:min-h-0 touch-mobile:overflow-hidden",
            )}
            style={
              isMobile && mobileTallPanel && mobileDrillMaxH !== undefined
                ? { maxHeight: mobileDrillMaxH }
                : // Desktop knowledge pill: cap height so the space list scrolls
                  // internally instead of growing past the viewport.
                  !isMobile && variant === "knowledge"
                  ? { maxHeight: KNOWLEDGE_PANEL_MAX_H }
                  : undefined
            }
          >
            {variant === "plus" && showFileUpload && (!isMobile || (isMobile && mobilePanel === "root")) && (
              <DropdownMenuItem
                disabled={fileUploadDisabled}
                onSelect={(e) => {
                  e.preventDefault();
                  if (fileUploadDisabled) return;
                  onFileUploadClick?.();
                }}
                className="flex h-8 cursor-pointer items-center gap-2 rounded-lg px-2 outline-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-40"
              >
                <Outlined.Attachment size={16} className="text-text-2" />
                <span className="text-[14px] font-normal text-slate-700">
                  {localize("com_ui_upload_files")}
                </span>
              </DropdownMenuItem>
            )}

            {/* Upload folder — only rendered when the caller supplies a handler, i.e.
            task mode. Daily chat has no agent workspace to rebuild a tree in. */}
            {variant === "plus" &&
              showFileUpload &&
              onFolderUploadClick &&
              (!isMobile || (isMobile && mobilePanel === "root")) && (
                <DropdownMenuItem
                  disabled={fileUploadDisabled}
                  onSelect={(e) => {
                    e.preventDefault();
                    if (fileUploadDisabled) return;
                    onFolderUploadClick();
                  }}
                  className="flex h-8 cursor-pointer items-center gap-2 rounded-lg px-2 outline-none data-[disabled]:cursor-not-allowed data-[disabled]:opacity-40"
                >
                  <Outlined.FolderClose size={16} className="text-text-2" />
                  <span className="text-[14px] font-normal text-slate-700">
                    {localize("com_ui_upload_folder")}
                  </span>
                </DropdownMenuItem>
              )}

            {/* Knowledge pill: show the SPACES list directly — no drill, no sub.
            Same layout on both surfaces; only the outer width / position adapt
            to the smaller screen, plus the mobile-only heading below. */}
            {variant === "knowledge" && (
              <div className="flex min-h-0 w-full flex-1 flex-col">
                {/* Mobile keeps the heading: the narrow toolbar can collapse the pill
                trigger to icon-only (`compact`), leaving this as the only place
                the name shows. On desktop the trigger reads "知识空间" beside it. */}
                {isMobile && (
                  <p className="mb-1 shrink-0 px-2 py-[5px] text-[14px] font-medium leading-[22px] text-[#1A1A1A]">
                    {localize("com_ui_knowledge_space")}
                  </p>
                )}
                <KnowledgeListPanel
                  placeholder={localize("com_chat_knowledge_placeholder_search_space")}
                  keyword={spaceKeyword}
                  setKeyword={setSpaceKeyword}
                  items={spaces}
                  selectedItems={selectedKnowledgeSpaces}
                  onToggle={(item) => handleToggle(item, "space")}
                  isFetching={spaceFetching}
                  hasMore={hasMoreSpaces}
                  onLoadMore={loadMoreSpaces}
                  isError={spaceError}
                  onRetry={() => { void retrySpaces(); }}
                  emptyText={localize("com_chat_knowledge_empty_no_spaces")}
                />
              </div>
            )}

            {/* 技能 — preview-gated unified entry (list + upload + manage); replaces 添加 Skill below.
            Desktop: side panel. Mobile: drill row on the root, panel in place of it. */}
            {variant === "plus" && (!isMobile || mobilePanel === "root") && (
              <SkillMenuEntries
                selected={selectedSkills}
                onChange={onSkillsChange ?? (() => undefined)}
                onUpload={openSkillUpload}
                onOpenMobile={isMobile ? () => setMobilePanel("skill") : undefined}
              />
            )}
            {variant === "plus" && isMobile && mobilePanel === "skill" && (
              <SkillMenuPanel
                selected={selectedSkills}
                onChange={onSkillsChange ?? (() => undefined)}
                onUpload={openSkillUpload}
                onBack={() => setMobilePanel("root")}
              />
            )}

            {/* F035 (PRD §4.1.3) — 任务模式组：以分隔线与上方通用上下文组隔开。
            桌面端与移动端 root 面板都展示；进入任务模式跳转 /linsight。 */}
            {variant === "plus" &&
              showTaskModeEntry &&
              (!isMobile || (isMobile && mobilePanel === "root")) && (
                <>
                  <div className="my-1 h-px bg-slate-100" />
                  <DropdownMenuItem
                    onSelect={() => {
                      // Close the menu before navigating: keeping it open while the
                      // trigger unmounts on route change leaves the popover anchorless
                      // and it jumps to the top-left corner.
                      setRootOpen(false);
                      onEnterTaskMode?.();
                    }}
                    className="flex h-8 cursor-pointer items-center gap-2 rounded-lg px-2 outline-none"
                  >
                    <Outlined.ListSuccess
                      size={16}
                      className={taskModeActive ? "text-blue-500" : "text-text-2"}
                    />
                    <span
                      className={cn(
                        "flex-1 text-[14px] font-normal",
                        taskModeActive ? "text-blue-500" : "text-slate-700",
                      )}
                    >
                      {localize("com_linsight_task_mode")}
                    </span>
                    {taskModeActive && <Outlined.Check size={14} className="text-blue-500" />}
                  </DropdownMenuItem>
                </>
              )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </SkillUploadHost>
  );
};
