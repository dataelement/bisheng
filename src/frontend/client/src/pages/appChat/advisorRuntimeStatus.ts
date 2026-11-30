import type { ChatMessageType } from '~/@types/chat';

export type AdvisorRuntimeStatus = 'processing' | 'completed' | 'failed' | 'disconnected';

/** Keep only a bounded, content-free receipt for the current native Assistant turn. */
export function withAdvisorRuntimeStatus<T extends ChatMessageType>(messages: T[], status: AdvisorRuntimeStatus): T[] {
  let question = -1;
  messages.forEach((message, index) => { if (message.category === 'question') question = index; });
  if (question < 0) return messages;
  const index = messages.findIndex((message, i) => i > question && message.category === 'advisor_status');
  const previous = index < 0 ? undefined : messages[index].message;
  const previousStatus = previous && typeof previous === 'object' && 'status' in previous ? previous.status : undefined;
  if (['completed', 'failed', 'disconnected'].includes(String(previousStatus))) return messages;
  const receipt = { ...messages[question], id: undefined, category: 'advisor_status', isSend: false,
    message: { status }, end: true, files: [], thought: undefined, reasoning_log: undefined } as T;
  return index < 0 ? [...messages, receipt] : messages.map((message, i) => i === index ? receipt : message);
}
