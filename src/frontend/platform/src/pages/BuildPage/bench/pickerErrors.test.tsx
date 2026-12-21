import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import OrgKbConfig from './OrgKbConfig';

const mock = vi.hoisted(() => ({ kb: vi.fn(), report: vi.fn(), notice: vi.fn() }));
vi.mock('@/controllers/API/knowledgeSpace', () => ({ listVisibleSpaces: mock.kb }));
vi.mock('@/hooks/useKnowledgePageScope', () => ({ useKnowledgePageScope: () => ({ scopes: { ordinary: { identityKey: 'user:7', tenantId: 101, managementTenantId: 101 } } }) }));
const clients: QueryClient[] = [];
function wrapper({ children }: { children: ReactNode }) { return <QueryClientProvider client={clients[clients.length - 1]}>{children}</QueryClientProvider>; }
vi.mock('@/controllers/request', () => ({ showApiError: mock.report }));
vi.mock('@bisheng/ui', async (original) => ({ ...await original<typeof import('@bisheng/ui')>(), notification: { open: mock.notice } }));
beforeEach(() => { vi.clearAllMocks(); clients.push(new QueryClient({ defaultOptions: { queries: { retry: false } } })); });
afterEach(() => { cleanup(); clients.splice(0).forEach(client => client.clear()); });

it('offers retry instead of an empty knowledge picker after failure', async () => {
    const error = new Error('Unavailable');
    mock.kb.mockRejectedValueOnce(error).mockResolvedValueOnce({ data: [] });
    render(<OrgKbConfig orgKbs={[]} onChange={vi.fn()} />, { wrapper });
    const retry = await screen.findByRole('button', { name: 'build.retry' });
    expect(mock.report).toHaveBeenCalledWith(error);
    expect(mock.notice).not.toHaveBeenCalled();
    expect(screen.queryByText('bench.noMatchKbs')).not.toBeInTheDocument();
    fireEvent.click(retry);
    await waitFor(() => expect(mock.kb).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'build.retry' })).not.toBeInTheDocument());
});

it('retains existing knowledge rows when a later search fails', async () => {
    mock.kb.mockResolvedValueOnce({ data: [{ id: 1, name: 'Knowledge A' }] }).mockRejectedValueOnce(new Error('Search failed'));
    render(<OrgKbConfig orgKbs={[]} onChange={vi.fn()} />, { wrapper });
    await screen.findByText('Knowledge A');
    fireEvent.change(screen.getByPlaceholderText('bench.searchKbName'), { target: { value: 'Knowledge' } });
    await screen.findByRole('button', { name: 'build.retry' });
    expect(screen.getByText('Knowledge A')).toBeVisible();
    expect(mock.notice).not.toHaveBeenCalled();
});
