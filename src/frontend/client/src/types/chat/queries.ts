import type { InfiniteData } from '@tanstack/react-query';
import type * as s from './schemas';

// Parameters for listing conversations (e.g., for pagination)
export type ConversationListParams = {
  limit?: number;
  before?: string | null;
  after?: string | null;
  order?: 'asc' | 'desc';
  pageNumber: string;
  conversationId?: string;
  isArchived?: boolean;
  tags?: string[];
};

// Type for the response from the conversation list API
export type ConversationListResponse = {
  conversations: s.TConversation[];
  pageNumber: string;
  pageSize: string | number;
  pages: string | number;
  messages: s.TMessage[];
};

export type ConversationData = InfiniteData<ConversationListResponse>;
