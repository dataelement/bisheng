import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { RTConfig } from './RTConfig';
import { discoverTrainingModels, listManagedTrainingServices } from '@/controllers/API/finetuneV2';
import { showApiError } from '@/controllers/request';

vi.mock('@/controllers/API/finetuneV2', () => ({ listManagedTrainingServices: vi.fn(), discoverTrainingModels: vi.fn(), addTrainingService: vi.fn(), deleteTrainingService: vi.fn() }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({ bsConfirm: vi.fn() }));

beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listManagedTrainingServices).mockResolvedValue([{ id: 60, server: 'Training GPU', sft_endpoint: 'https://training.example.com' }]);
});
afterEach(cleanup);

it('handles a failed service test at the event boundary and allows retry', async () => {
    const failure = new Error('Service unavailable');
    vi.mocked(discoverTrainingModels).mockRejectedValueOnce(failure).mockResolvedValueOnce({ models: [] });
    render(<RTConfig open onChange={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'finetune.testAndDiscover' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('finetune.serviceTestFailed');
    expect(showApiError).toHaveBeenCalledWith(failure);
    expect(screen.getByRole('button', { name: 'finetune.testAndDiscover' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'finetune.testAndDiscover' }));
    expect(await screen.findByText('finetune.serviceModelsFound')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('consumes a service management list rejection at the effect boundary', async () => {
    const failure = new Error('List unavailable');
    vi.mocked(listManagedTrainingServices).mockRejectedValueOnce(failure);
    render(<RTConfig open onChange={vi.fn()} />);
    await waitFor(() => expect(showApiError).toHaveBeenCalledWith(failure));
});
