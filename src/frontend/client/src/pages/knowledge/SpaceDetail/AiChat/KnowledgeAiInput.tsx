import { useSendInputMethod } from "~/hooks/useSendInputMethod";
/**
 * KnowledgeAiInput — chat input for knowledge AI assistant.
 *
 * Features:
 * - Standard <textarea> for text input
 * - Tag badge overlays top-left of first line; text-indent clears the badge; outer wrapper scrolls so badge moves with text
 * - '#' key opens TagPicker; selecting a tag sets the badge (max 1)
 * - Backspace at the leading tag highlights it, then removes it
 *
 * Variants (frame only — internal layout is identical):
 * - `box`  (default) standalone floating input — rounded-[20px] white card with subtle
 *           border and shadow. Matches the bottom-dock collapsed state.
 * - `line` flush input inside a chat card — no border/shadow/rounded; a thin top divider
 *           visually separates it from the messages above.
 *
 * The component renders no outer padding; the parent owns positioning and spacing.
 */
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { SendIcon } from "~/components/svg";
import AiModelSelect from "~/components/Chat/AiModelSelect";
import { isPassiveReferenceKey } from "~/components/Chat/Input/useComposerReferenceDeletion";
import type { BsConfig } from "~/api/chatApi";
import { TagPicker } from "./TagPicker";
import {
  useLocalize,
  usePrefersMobileLayout,
  useScrollRevealRef,
} from "~/hooks";
import SpeechToTextComponent from "~/components/Voice/SpeechToText";
import { useGetWorkbenchModelsQuery } from "~/hooks/queries/data-provider";
import { cn } from "~/utils";
import { useVoiceDraft } from "~/hooks/Input/useVoiceDraft";
import "~/components/Chat/inline-chat-reference.css";

export type KnowledgeInputTag = { id: number; name: string };

interface KnowledgeAiInputProps {
  availableTags: { id: number; name: string }[];
  tagsLoading?: boolean;
  tagsError?: boolean;
  onTagPickerOpen?: () => void;
  onRetryTags?: () => void;
  modelOptions?: BsConfig["models"];
  modelValue?: number;
  /** User picked a model — the dock owns the selection, this input never
   *  writes it (it used to write the global atom shared with /c). */
  onModelChange?: (val: string) => void;
  /** Value repair by AiModelSelect — applied but never remembered. */
  onModelAutoChange?: (val: string) => void;
  isStreaming: boolean;
  disabled?: boolean;
  onSend: (text: string, files?: any[] | null, tag?: KnowledgeInputTag) => void;
  onStop: () => void;
  /** Visual frame; see file header. Defaults to "box". */
  variant?: "box" | "line";
  /** Notifies parent when the textarea gains/loses focus — used by the dock to
   *  drive the mobile keyboard-up grey overlay. */
  onFocusChange?: (focused: boolean) => void;
  /** Overrides the default placeholder (which advertises the `#` tag picker). */
  placeholder?: string;
}

export function KnowledgeAiInput({
  availableTags,
  tagsLoading = false,
  tagsError = false,
  onTagPickerOpen,
  onRetryTags,
  modelOptions,
  modelValue = 0,
  onModelChange,
  onModelAutoChange,
  isStreaming,
  disabled,
  onSend,
  onStop,
  variant = "box",
  onFocusChange,
  placeholder,
}: KnowledgeAiInputProps) {
  const outerScrollRevealRef = useScrollRevealRef<HTMLDivElement>();
  const localize = useLocalize();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const badgeRef = useRef<HTMLSpanElement>(null);
  const [badgeIndentPx, setBadgeIndentPx] = useState<number | undefined>(
    undefined,
  );
  const [inputText, setInputText] = useState("");
  const voice = useVoiceDraft(textareaRef, inputText, setInputText);
  const [selectedTag, setSelectedTag] = useState<KnowledgeInputTag | null>(
    null,
  );
  const [showPicker, setShowPicker] = useState(false);
  const [pickerSearch, setPickerSearch] = useState("");
  useEffect(() => { if (showPicker) onTagPickerOpen?.(); }, [showPicker, onTagPickerOpen]);
  const [tagDeleteHighlight, setTagDeleteHighlight] = useState(false);
  /** Restacks the input from single-row to two-row when the textarea wraps.
   *  Only escalates (one-way) to avoid oscillation; resets when the input is cleared. */
  const [multiline, setMultiline] = useState(false);
  const isComposingRef = useRef(false);
  const isH5 = usePrefersMobileLayout();
  const { onSendPointerDown, consumeTouchSend } = useSendInputMethod();

  /** Two-row layout: textarea on top, model + controls below. Single-row otherwise.
   *  Mobile is always two-row (matches the channel article dock) — the extra controls
   *  (tag picker / model / voice) don't fit comfortably on one line on phones. */
  const stacked = variant === "line" || multiline || isH5;

  // Voice input: check if ASR model is available
  const { data: modelData } = useGetWorkbenchModelsQuery();
  const showVoice = !!modelData?.asr_model?.id;

  // Grow textarea with content; outer wrapper applies max-h-48 + scroll so tag and text scroll together.
  // Also escalates the layout to two-row once the text wraps past a single line.
  const autoResize = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const next = el.scrollHeight;
    el.style.height = `${next}px`;
    // leading-5 = 20px line-height; >30px ≈ second line has wrapped/started.
    if (next > 30) setMultiline(true);
  }, []);

  useEffect(() => {
    autoResize();
  }, [inputText, badgeIndentPx, autoResize]);

  // Reset to single-row when the input is cleared (incl. parent-driven clears on send).
  useEffect(() => {
    if (!inputText) setMultiline(false);
  }, [inputText]);

  // Use the same spacing as the inline reference in the shared composer.
  useLayoutEffect(() => {
    const el = badgeRef.current;
    if (!selectedTag || !el) {
      setBadgeIndentPx(undefined);
      return;
    }
    const apply = () => {
      const gap = Number.parseFloat(getComputedStyle(el).marginInlineEnd) || 0;
      setBadgeIndentPx(el.getBoundingClientRect().width + gap);
    };
    apply();
    const ro = new ResizeObserver(() => apply());
    ro.observe(el);
    return () => ro.disconnect();
  }, [selectedTag]);

  useEffect(() => {
    setTagDeleteHighlight(false);
  }, [inputText, selectedTag?.id]);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!selectedTag || !el || el.disabled) return;
    el.focus({ preventScroll: true });
    // The tag is drawn before the first character of the textarea.
    el.setSelectionRange(0, 0);
  }, [selectedTag]);

  // Keep the DOM placeholder synchronized when a tag selects the shorter prompt.
  const resolvedPlaceholder = selectedTag
    ? localize("com_knowledge.ai_input_placeholder_short")
    : (placeholder ?? localize("com_knowledge.ai_input_placeholder"));
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (el) {
      el.placeholder = resolvedPlaceholder;
    }
  }, [resolvedPlaceholder]);

  // Detect '#' trigger for tag picker
  const handleInput = useCallback(
    (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      const val = e.target.value;
      voice.handleEdit(val);
      setInputText(val);

      if (isComposingRef.current) return;

      // Check if last character typed is '#' or is part of a '#xxx' pattern
      const cursorPos = e.target.selectionStart ?? val.length;
      const textBefore = val.substring(0, cursorPos);
      const hashIdx = textBefore.lastIndexOf("#");

      if (hashIdx >= 0 && !selectedTag) {
        const afterHash = textBefore.substring(hashIdx + 1);
        if (!afterHash.includes(" ") && !afterHash.includes("\n")) {
          setShowPicker(true);
          setPickerSearch(afterHash);
          return;
        }
      }
      setShowPicker(false);
    },
    [selectedTag, voice],
  );

  // Select a tag from the picker
  const handleTagSelect = useCallback(
    (tagName: string) => {
      const tagObj = availableTags.find((t) => t.name === tagName);
      if (tagObj) {
        setSelectedTag(tagObj);
      }
      setShowPicker(false);

      // Remove the '#...' text from input
      if (textareaRef.current) {
        const cursorPos =
          textareaRef.current.selectionStart ?? inputText.length;
        const textBefore = inputText.substring(0, cursorPos);
        const hashIdx = textBefore.lastIndexOf("#");
        if (hashIdx >= 0) {
          const newText =
            inputText.substring(0, hashIdx) + inputText.substring(cursorPos);
          setInputText(newText);
        }
      }

      // Keep the textarea active inside the pick gesture on mobile browsers.
      textareaRef.current?.focus({ preventScroll: true });
    },
    [availableTags, inputText],
  );

  // Remove tag badge
  const handleRemoveTag = useCallback(() => {
    setTagDeleteHighlight(false);
    setSelectedTag(null);
    textareaRef.current?.focus();
  }, []);

  const handleTagDeletion = useCallback((input: HTMLTextAreaElement) => {
    if (!selectedTag || input.disabled || input.selectionStart !== 0 || input.selectionEnd !== 0) return false;
    if (tagDeleteHighlight) handleRemoveTag();
    else setTagDeleteHighlight(true);
    return true;
  }, [selectedTag, tagDeleteHighlight, handleRemoveTag]);

  useEffect(() => {
    const input = textareaRef.current;
    if (!input) return;
    const handleBeforeInput = (event: InputEvent) => {
      if (event.inputType === "deleteContentBackward" && event.cancelable && !event.defaultPrevented
        && !isComposingRef.current && !event.isComposing && handleTagDeletion(input)) {
        event.preventDefault();
      }
    };
    input.addEventListener("beforeinput", handleBeforeInput);
    return () => input.removeEventListener("beforeinput", handleBeforeInput);
  }, [handleTagDeletion]);

  // Handle send
  const handleSend = useCallback(
    (touchSend = false) => {
      if (voice.busy) return;
      if (isStreaming || disabled || !inputText.trim()) return;
      onSend(inputText.trim(), null, selectedTag ?? undefined);
      setInputText("");
      setSelectedTag(null);
      // A touch send dismisses the keyboard; mouse and keyboard sends keep focus.
      // The grey overlay (driven by focus → keyboardVisible) clears instead of lingering.
      if (touchSend) textareaRef.current?.blur();
    },
    [voice.busy, isStreaming, disabled, inputText, selectedTag, onSend],
  );

  // Handle keydown
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (isComposingRef.current || e.nativeEvent.isComposing || e.keyCode === 229) return;

      const deletesTag = e.key === "Backspace" || (e.key === "Delete" && !e.currentTarget.value);
      if (
        deletesTag && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey &&
        handleTagDeletion(e.currentTarget)
      ) {
        e.preventDefault();
        return;
      }

      if (!isPassiveReferenceKey(e.key)) setTagDeleteHighlight(false);

      // Enter to send (no Shift)
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (showPicker) return; // Let TagPicker handle
        handleSend();
      }

      if (e.key === "Escape") {
        if (showPicker) {
          setShowPicker(false);
          return;
        }
        if (tagDeleteHighlight) e.preventDefault();
      }
    },
    [showPicker, handleSend, tagDeleteHighlight, handleTagDeletion],
  );

  const modelSelect = (
    <AiModelSelect
      options={modelOptions}
      value={modelValue}
      disabled={disabled || isStreaming || !modelOptions?.length}
      onChange={(val) => onModelChange?.(val)}
      onAutoChange={onModelAutoChange}
    />
  );

  const sendControls = (
    <div className="flex shrink-0 items-center gap-2">
      {showVoice && (
        <SpeechToTextComponent
          {...voice.props}
          disabled={disabled || isStreaming}
          realtime={!!modelData?.asr_model?.realtime}
          modelId={modelData?.asr_model?.id}
        />
      )}
      {isStreaming ? (
        <button
          type="button"
          className="btn-brand-primary flex h-8 w-8 items-center justify-center rounded-full bg-primary text-text-primary outline-offset-4 transition-all duration-200"
          onClick={onStop}
          aria-label="Stop generating"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
            className="icon-lg text-surface-primary"
          >
            <rect
              x="7"
              y="7"
              width="10"
              height="10"
              rx="1.25"
              fill="currentColor"
            />
          </svg>
        </button>
      ) : (
        <button
          type="button"
          onPointerDown={onSendPointerDown}
          onClick={(event) => handleSend(consumeTouchSend(event))}
          disabled={disabled || voice.busy || !inputText.trim()}
          className="btn-brand-primary flex h-8 w-8 items-center justify-center rounded-full bg-primary text-text-primary outline-offset-4 transition-all duration-200 disabled:cursor-not-allowed disabled:text-text-secondary disabled:opacity-10"
          aria-label="Send message"
          data-testid="send-button"
        >
          <SendIcon size={18} />
        </button>
      )}
    </div>
  );

  return (
    <div
      className={cn(
        "relative flex w-full bg-white p-3",
        variant === "box"
          ? "rounded-[20px] touch-mobile:rounded-2xl border border-border-base shadow-[0_2px_12px_rgba(0,0,0,0.06)]"
          : "border-t border-[#EBEBEB]",
        stacked ? "flex-col gap-2" : "items-center gap-2",
      )}
    >
      {/* The absolute anchor is inside the one-pixel input border. */}
      {showPicker && (
        <div className={cn("absolute bottom-full z-20 mb-[5px]", variant === "box" ? "-inset-x-px" : "inset-x-0")}>
          <TagPicker
            tags={availableTags
              .filter((t) => !selectedTag || t.id !== selectedTag.id)
              .map((t) => t.name)}
            loading={tagsLoading}
            failed={tagsError}
            onRetry={onRetryTags}
            searchText={pickerSearch}
            onSelect={handleTagSelect}
            onClose={() => setShowPicker(false)}
          />
        </div>
      )}

      {/* Single-row: model on the left, inline with the textarea. */}
      {!stacked && (
        <div className="min-w-0 max-w-[min(200px,40%)] shrink-0">
          {modelSelect}
        </div>
      )}

      {/* Textarea + tag badge. The badge overlays the first line; outer wrapper scrolls so the badge moves with text. */}
      <div className={cn(stacked ? "w-full" : "min-w-0 flex-1")}>
        <div
          ref={outerScrollRevealRef}
          className="max-h-48 overflow-y-auto overflow-x-hidden scrollbar-on-scroll"
        >
          <div className="relative text-sm leading-5">
            {selectedTag && (
              <span
                ref={badgeRef}
                className="dsh-inline-reference absolute start-0 top-0 z-10 box-border"
                style={{ maxWidth: "min(240px, 90%)" }}
                data-reference-kind="tag"
                data-selected={tagDeleteHighlight ? "" : undefined}
              >
                <span className="dsh-inline-reference-label">
                  #{selectedTag.name}
                </span>
              </span>
            )}
            <textarea
              ref={textareaRef}
              value={inputText}
              onChange={handleInput}
              onKeyDown={handleKeyDown}
              onPointerDown={() => setTagDeleteHighlight(false)}
              onSelect={(event) => {
                const { selectionStart, selectionEnd } = event.currentTarget;
                if (selectionStart !== 0 || selectionEnd !== 0) setTagDeleteHighlight(false);
              }}
              onCompositionStart={() => {
                setTagDeleteHighlight(false);
                voice.compositionStart();
                isComposingRef.current = true;
              }}
              onCompositionEnd={() => {
                voice.compositionEnd();
                isComposingRef.current = false;
              }}
              onFocus={() => onFocusChange?.(true)}
              onBlur={() => {
                setTagDeleteHighlight(false);
                onFocusChange?.(false);
              }}
              disabled={disabled || isStreaming}
              placeholder={resolvedPlaceholder}
              rows={1}
              className="block w-full min-h-5 resize-none overflow-hidden bg-transparent text-sm leading-5 text-text-primary outline-none placeholder-text-3"
              style={{
                textIndent: selectedTag ? `${badgeIndentPx ?? 0}px` : undefined,
              }}
              data-testid="knowledge-ai-input"
              data-composer-chip-selected={tagDeleteHighlight ? "" : undefined}
            />
          </div>
        </div>
      </div>

      {/* Controls. Single-row: mic + send pinned right. Stacked: model on the left, mic + send on the right. */}
      <div
        className={cn(
          "flex items-center",
          stacked ? "w-full justify-between gap-2" : "shrink-0",
        )}
      >
        {stacked && (
          <div className="min-w-0 max-w-[min(240px,60%)]">{modelSelect}</div>
        )}
        {sendControls}
      </div>
    </div>
  );
}
