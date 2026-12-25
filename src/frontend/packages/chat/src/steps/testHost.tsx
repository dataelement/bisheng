import { render } from '@testing-library/react';
import type { ReactElement, ReactNode } from 'react';
import { ChatHostProvider, type ChatHost } from '../components/ChatHost';

/** Renders under a host whose copy is the key itself. */
export function renderInHost(element: ReactElement, host: Partial<ChatHost> = {}) {
  const value: ChatHost = {
    localize: key => key,
    copyText: () => undefined,
    ...host,
  };
  return render(element, { wrapper: ({ children }: { children: ReactNode }) => <ChatHostProvider value={value}>{children}</ChatHostProvider> });
}
