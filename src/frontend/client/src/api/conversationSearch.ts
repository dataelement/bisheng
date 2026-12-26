import request from './request';

export type ConversationHit = {
  chat_id: string;
  flow_id: string;
  flow_type: number;
  title: string;
  project?: string;
  app?: string;
  updated: string;
  target?: string;
  snippet?: string;
};
type Results = { items: ConversationHit[]; next: number | null; total: number; indexing: boolean };
export type HistoryWindow = {
  items: { id: string; question: boolean; text: string }[];
  older: string | null;
  newer: string | null;
};

export async function searchConversations(
  keyword: string,
  offset: number,
  signal?: AbortSignal,
): Promise<Results> {
  const response = await request.post('/api/v1/chat/search', { keyword, offset }, { signal });
  if (!response.data?.items) throw new Error('Search unavailable');
  return response.data;
}

export async function locateConversation(
  chat_id: string,
  target: string,
  direction: 'around' | 'older' | 'newer',
  signal?: AbortSignal,
): Promise<HistoryWindow | null> {
  const response = await request.post('/api/v1/chat/locate', { chat_id, target, direction }, { signal });
  return response.data ?? null;
}
