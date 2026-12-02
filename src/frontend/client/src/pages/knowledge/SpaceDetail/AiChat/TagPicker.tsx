/**
 * TagPicker — floating popup that displays available tags.
 * Triggered when user types '#' in the chat input.
 * Supports keyboard navigation and click selection.
 */
import { Button } from "@bisheng/ui";
import { useEffect, useState } from "react";
import { useLocalize, useScrollRevealRef } from "~/hooks";
import "~/components/Chat/composer-menu.css";

interface TagPickerProps {
    tags: string[];
    loading?: boolean;
    failed?: boolean;
    onRetry?: () => void;
    searchText: string; // text after '#' for filtering
    onSelect: (tag: string) => void;
    onClose: () => void;
}

export function TagPicker({ tags, searchText, onSelect, onClose, loading = false, failed = false, onRetry }: TagPickerProps) {
    const localize = useLocalize();
    const [activeIndex, setActiveIndex] = useState(0);
    const listScrollRevealRef = useScrollRevealRef<HTMLDivElement>();

    // Filter tags by search text
    const filtered = tags.filter(t =>
        t.toLowerCase().includes(searchText.toLowerCase())
    );

    // Reset active index when filter changes
    useEffect(() => {
        setActiveIndex(0);
    }, [searchText, tags]);

    // Keyboard navigation
    useEffect(() => {
        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.isComposing || e.keyCode === 229) return;
            if (loading || failed) { if (e.key === "Escape") onClose(); return; }
            if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIndex(prev => Math.max(0, Math.min(prev + 1, filtered.length - 1)));
            } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIndex(prev => Math.max(prev - 1, 0));
            } else if (e.key === "Enter" && filtered.length > 0) {
                e.preventDefault();
                onSelect(filtered[Math.min(activeIndex, filtered.length - 1)]);
            } else if (e.key === "Escape") {
                e.preventDefault();
                onClose();
            }
        };

        window.addEventListener("keydown", handleKeyDown);
        return () => window.removeEventListener("keydown", handleKeyDown);
    }, [filtered, activeIndex, onSelect, onClose, loading, failed]);

    return (
        <div className="dsh-chat-menu dsh-command-panel dsh-tag-picker flex max-h-[200px] flex-col">
            <div ref={listScrollRevealRef} className="min-h-0 overflow-y-auto overscroll-contain scrollbar-on-scroll">
                {loading ? (
                    <p role="status" className="px-2 py-1.5 text-center text-body-sm text-text-3">{localize("com_ui_loading")}</p>
                ) : failed ? (
                    <div role="alert" className="px-2 py-1.5 text-center text-body-sm text-danger">
                        {localize("com_knowledge.load_tags_failed")}
                        <Button type="button" color="primary" variant="text" size="small" className="ml-2" onClick={onRetry}>{localize("com_ui_retry")}</Button>
                    </div>
                ) : filtered.length === 0 ? (
                    <p className="px-2 py-1.5 text-center text-body-sm text-text-3">{localize(tags.length ? "com_knowledge.no_matched_tags" : "com_knowledge.no_tags")}</p>
                ) : filtered.map((tag, i) => (
                    <button
                        key={tag}
                        type="button"
                        className="dsh-tag-picker-option flex w-full items-center gap-2 text-start"
                        data-highlighted={i === activeIndex || undefined}
                        onMouseEnter={() => setActiveIndex(i)}
                        onClick={() => onSelect(tag)}
                    >
                        <span className="w-3.5 shrink-0 text-center text-blue-500">#</span>
                        <span className="dsh-command-name">{tag}</span>
                    </button>
                ))}
            </div>
        </div>
    );
}
