import { useSyncExternalStore } from "react";

const key = "bisheng:chat-blank-diagnostics";
const listeners = new Set<() => void>();
const windowMs = 30_000;
type Entry = { at: number; event: string; [field: string]: unknown };
const entries: Entry[] = [];

function readEnabled() {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

let enabled = readEnabled();
function syncEnabled() {
  enabled = readEnabled();
  if (!enabled) entries.length = 0;
  listeners.forEach((notify) => notify());
}

// Desktop settings and chat can live in separate WebContentsViews.
function subscribe(notify: () => void) {
  listeners.add(notify);
  window.addEventListener("storage", syncEnabled);
  window.addEventListener("focus", syncEnabled);
  syncEnabled();
  return () => {
    listeners.delete(notify);
    if (!listeners.size) {
      window.removeEventListener("storage", syncEnabled);
      window.removeEventListener("focus", syncEnabled);
    }
  };
}

export function useChatDiagnosticsEnabled() {
  return useSyncExternalStore(subscribe, () => enabled);
}

export function setChatDiagnosticsEnabled(next: boolean) {
  if (next) localStorage.setItem(key, "1");
  else localStorage.removeItem(key);
  syncEnabled();
}

function record(event: string, fields: Record<string, unknown>) {
  const at = Date.now();
  entries.push({ ...fields, at, event });
  while (entries.length > 300 || entries[0].at < at - windowMs) entries.shift();
}

export function recordChatHistory(conversationId: string, phase: "start" | "result" | "error" | "ignored" | "skip", rows?: number) {
  if (enabled && listeners.size) record("history", { conversationId, phase, rows });
}

function geometry(node: Element | null) {
  if (!node) return null;
  const { x, y, width, height } = node.getBoundingClientRect();
  const { display, visibility, opacity } = getComputedStyle(node);
  return { x, y, width, height, display, visibility, opacity };
}

export function captureChatLayout(root: HTMLElement | null) {
  const scroll = root?.querySelector(".dsh-chat-message-scroll");
  if (!scroll) return null;
  const users = scroll.querySelectorAll(".dsh-user-message");
  const assistants = scroll.querySelectorAll(".dsh-assistant-message");
  const { scrollTop, scrollHeight, clientHeight } = scroll;
  const rect = scroll.getBoundingClientRect();
  const hit = document.elementFromPoint?.(rect.x + rect.width / 2, rect.y + rect.height / 2);
  return {
    scrollTop, scrollHeight, clientHeight, container: geometry(scroll),
    centerInside: !!hit && scroll.contains(hit),
    users: users.length, assistants: assistants.length,
    lastUser: geometry(users.item(users.length - 1)),
    lastAssistant: geometry(assistants.item(assistants.length - 1)),
  };
}

type Sample = {
  routeId: string;
  conversationId: string;
  messages: number;
  listed: number;
  loading: boolean;
  streaming: boolean;
  historyError: boolean;
  liveRows: number;
  runStatus?: string;
  thinkingSegments?: number;
  tools?: number;
};

export function recordChatSample(event: "change" | "sample" | "save", fields: Sample, root: HTMLElement | null) {
  if (!enabled) return;
  record(event, {
    ...fields, visibility: document.visibilityState,
    viewport: [window.innerWidth, window.innerHeight],
    layout: captureChatLayout(root),
  });
}

export function exportChatSnapshot() {
  const now = Date.now();
  return JSON.stringify({
    capturedAt: new Date(now).toISOString(),
    userAgent: navigator.userAgent,
    entries: entries.filter(({ at }) => at >= now - windowMs),
  }, null, 2);
}
