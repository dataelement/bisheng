import { useCallback, useMemo, useRef, useState } from 'react';
import type { SetStateAction } from 'react';
import type { SelectedOrgKb } from '~/store/modeltype';
import { asKnowledgeSpaces } from '~/utils/knowledgeTagSelection';

// Survives composer edits that spread a selection, but never enters localStorage.
export const RESTORED_KNOWLEDGE = Symbol('restored knowledge selection');
export type ConversationKnowledge = SelectedOrgKb & { [RESTORED_KNOWLEDGE]?: string };

const EMPTY: ConversationKnowledge[] = [];
const selectionKey = (userId: string, conversationId: string) =>
  `bs-conversation:${userId}:knowledge:${conversationId}`;

function readSelection(key: string): SelectedOrgKb[] | undefined {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(key) ?? 'null');
    if (Array.isArray(raw) && raw.every((item) => item && typeof item.id === 'string'
      && typeof item.name === 'string' && ['org', 'space'].includes(item.type))) return asKnowledgeSpaces(raw);
  } catch { /* An unavailable record resolves to the conversation's initial scope. */ }
}

function writeSelection(key: string, value: SelectedOrgKb[]) {
  try { localStorage.setItem(key, JSON.stringify(value)); }
  catch { /* The mounted conversation retains its selection in memory. */ }
}

/** One account and conversation own both the picker value and the request scope. */
export function useConversationKnowledge(
  userId: string | undefined,
  conversationId: string,
  defaults: SelectedOrgKb[] = EMPTY,
  draftScope = 'chat',
) {
  const recordsRef = useRef(new Map<string, ConversationKnowledge[] | null>());
  const [records, setRecords] = useState(recordsRef.current);
  const scopedId = conversationId === 'new' ? `new:${draftScope}` : conversationId;
  const key = selectionKey(userId ?? '', scopedId);
  const initial = conversationId === 'new' ? defaults : EMPTY;
  // Only the selection restored on entry needs a visibility check.
  const restoredKnowledge = useMemo(() => {
    if (!userId) return;
    const saved = recordsRef.current.get(key);
    return saved === undefined
      ? readSelection(key)?.map((item) => ({ ...item, [RESTORED_KNOWLEDGE]: key }))
      : saved?.filter((item) => item[RESTORED_KNOWLEDGE] === key);
  }, [userId, key]);
  const saved = records.get(key);
  const selected = userId ? (saved === null ? initial : saved ?? restoredKnowledge ?? initial) : EMPTY;

  const setSelected = useCallback((update: SetStateAction<ConversationKnowledge[]>) => {
    if (!userId) return;
    const saved = recordsRef.current.get(key);
    const current = saved === null ? initial : saved ?? restoredKnowledge ?? initial;
    const next = typeof update === 'function' ? update(current) : update;
    if (recordsRef.current.has(key) && JSON.stringify(next) === JSON.stringify(current)
      && next.every((item, index) => item[RESTORED_KNOWLEDGE] === current[index]?.[RESTORED_KNOWLEDGE])) return;
    recordsRef.current.set(key, next);
    writeSelection(key, next);
    setRecords(new Map(recordsRef.current));
  }, [userId, key, initial, restoredKnowledge]);

  // The turn supplies its captured scope, so a late response always saves the
  // selection belonging to that turn, even after the user opens another chat.
  const promoteSelection = useCallback((from: string, to: string, snapshot: SelectedOrgKb[]) => {
    if (!userId || from === to) return;
    const source = selectionKey(userId, from === 'new' ? `new:${draftScope}` : from);
    const target = selectionKey(userId, to);
    recordsRef.current.set(target, snapshot);
    writeSelection(target, snapshot);
    const draft = recordsRef.current.has(source) ? recordsRef.current.get(source) : readSelection(source);
    if (JSON.stringify(draft) === JSON.stringify(snapshot)) {
      recordsRef.current.set(source, null);
      try { localStorage.removeItem(source); } catch { /* Memory has already advanced. */ }
    }
    setRecords(new Map(recordsRef.current));
  }, [userId, draftScope]);

  return { selectedOrgKbs: selected, restoredKnowledge: restoredKnowledge ?? EMPTY, setSelectedOrgKbs: setSelected, promoteSelection };
}
