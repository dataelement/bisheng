/**
 * Keeps the message list at its end while an answer grows, until the user
 * scrolls up. Whoever scrolls up, by any distance, keeps their place; being at
 * the end again, the button and sending a message all resume following.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ChatMessage } from "~/api/chatApi";

/** Rounding of `scrollTop` on scaled displays. */
const AT_END_PX = 1;
/** Closer to the end than this, a way back is not worth a button. */
const BUTTON_DISTANCE_PX = 100;
/** Growth this soon after a press is the user opening something, not the answer. */
const INTERACTION_MS = 500;

interface UseFollowScrollOptions {
  conversationId: string;
  messages: ChatMessage[];
  isStreaming: boolean;
}

export function useFollowScroll({ conversationId, messages, isStreaming }: UseFollowScrollOptions) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [content, contentRef] = useState<HTMLDivElement | null>(null);
  const [showScrollBtn, setShowScrollBtn] = useState(false);
  const followingRef = useRef(true);
  const lastTopRef = useRef(0);
  const interactedAtRef = useRef(-Infinity);
  const streamingRef = useRef(isStreaming);
  streamingRef.current = isStreaming;

  /** Remember the position and show the button when the end is out of reach. */
  const settle = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    lastTopRef.current = el.scrollTop;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    setShowScrollBtn(!followingRef.current && distance >= BUTTON_DISTANCE_PX);
  }, []);

  const jumpToEnd = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    // Instant: a smooth scroll never catches up with an answer that keeps growing.
    el.scrollTop = el.scrollHeight;
    settle();
  }, [settle]);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight <= AT_END_PX) followingRef.current = true;
    else if (el.scrollTop < lastTopRef.current) followingRef.current = false;
    settle();
  }, [settle]);

  const handleInteraction = useCallback(() => {
    interactedAtRef.current = performance.now();
  }, []);

  const scrollToBottom = useCallback(() => {
    followingRef.current = true;
    jumpToEnd();
  }, [jumpToEnd]);

  // Another conversation, or one more question of the user: go to the end.
  const questionCount = messages.reduce((count, message) => count + (message.isCreatedByUser ? 1 : 0), 0);
  const seenRef = useRef({ conversationId, questionCount });
  useLayoutEffect(() => {
    const seen = seenRef.current;
    if (seen.conversationId !== conversationId || questionCount > seen.questionCount) followingRef.current = true;
    seenRef.current = { conversationId, questionCount };
    if (followingRef.current) jumpToEnd();
  }, [conversationId, questionCount, messages, isStreaming, jumpToEnd]);

  // Content that grows without a new message (images, Markdown, animations),
  // and a list that gets shorter because the composer got taller.
  useEffect(() => {
    if (!content || !scrollRef.current) return undefined;
    const observer = new ResizeObserver(() => {
      const opened = !streamingRef.current && performance.now() - interactedAtRef.current < INTERACTION_MS;
      if (followingRef.current && opened) followingRef.current = false;
      if (followingRef.current) jumpToEnd();
      else settle();
    });
    observer.observe(content);
    observer.observe(scrollRef.current);
    return () => observer.disconnect();
  }, [content, jumpToEnd, settle]);

  return { scrollRef, contentRef, showScrollBtn, scrollToBottom, handleScroll, handleInteraction };
}
