import { useCallback, useState } from 'react';

/** The data source a conversation queries. The name is only for display. */
export interface ConversationDataSource {
  id: string;
  name: string;
}

const storageKey = (userId: string, conversationId: string) => `bs-conversation:${userId}:data-source:${conversationId}`;

function read(key: string): ConversationDataSource | null {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key) ?? 'null');
    const value = raw as ConversationDataSource | null;
    return value && typeof value.id === 'string' && typeof value.name === 'string' ? value : null;
  } catch {
    return null;
  }
}

function write(key: string, value: ConversationDataSource | null) {
  try {
    if (value) localStorage.setItem(key, JSON.stringify(value));
    else localStorage.removeItem(key);
  } catch { /* The mounted conversation keeps its selection in memory. */ }
}

/** One selection per account and conversation, kept for its later messages (AC-70). */
export function useConversationDataSource(userId: string | undefined, conversationId: string) {
  const [records, setRecords] = useState<Record<string, ConversationDataSource | null>>({});
  const key = userId ? storageKey(userId, conversationId) : '';
  const selected = !key ? null : key in records ? records[key] : read(key);

  const setSelected = useCallback((value: ConversationDataSource | null) => {
    if (!key) return;
    write(key, value);
    setRecords((current) => ({ ...current, [key]: value }));
  }, [key]);

  /** The server named the conversation this turn started: its selection moves along. */
  const promote = useCallback((from: string, to: string, value: ConversationDataSource | null) => {
    if (!userId || from === to) return;
    const source = storageKey(userId, from);
    const target = storageKey(userId, to);
    write(source, null);
    write(target, value);
    setRecords((current) => ({ ...current, [source]: null, [target]: value }));
  }, [userId]);

  return { selected, setSelected, promote };
}
