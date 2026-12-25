import { createContext, useContext, type ReactNode } from 'react';

/** What the step rows and data answers need from the application around them. */
export interface ChatHost {
  localize: (key: string, options?: Record<string, unknown>) => string;
  /** Interface language, for dates in charts. */
  language?: string;
  copyText: (text: string) => void | Promise<unknown>;
  /** Open every "thoughts" row by default (a user preference). */
  showThinking?: boolean;
  /** Card for a classified tool failure; nothing when the host does not recognise it. */
  renderFailure?: (failureInfo: unknown) => ReactNode;
  /** Items behind a memory step. Without it the row states what happened and does not open. */
  renderMemoryItems?: (itemIds: string[]) => ReactNode;
}

const ChatHostContext = createContext<ChatHost>({ localize: key => key, copyText: () => undefined });

export const ChatHostProvider = ChatHostContext.Provider;
export const useChatHost = () => useContext(ChatHostContext);
