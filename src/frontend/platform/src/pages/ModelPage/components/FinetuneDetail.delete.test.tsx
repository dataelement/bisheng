import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { FinetuneDetail } from './FinetuneDetail';
import { deleteTaskApi } from '@/controllers/API/finetune';
import { showApiError } from '@/controllers/request';

vi.mock('i18next', () => ({ default: { t: (_key: string, options: { defaultValue: string }) => options.defaultValue } }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
vi.mock('@/controllers/API/finetune', () => ({ deleteTaskApi: vi.fn(), publishTaskApi: vi.fn(), unPublishTaskApi: vi.fn(), updataTaskNameApi: vi.fn() }));
vi.mock('@/controllers/API/finetuneV2', () => ({ getTrainingInfo: vi.fn().mockResolvedValue({ finetune: {
    id: 'delete-task', model_name: 'Delete fixture', base_model_name: 'base', status: 3, create_time: '',
} }), cancelTraining: vi.fn() }));

it('keeps the actual confirmation open after an async parent deletion fails and allows retry', async () => {
    let rejectDelete: (failure: unknown) => void = () => undefined;
    vi.mocked(deleteTaskApi).mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectDelete = reject; }))
        .mockResolvedValueOnce({ data: null } as Awaited<ReturnType<typeof deleteTaskApi>>);
    const onDelete = vi.fn(async () => { await deleteTaskApi('delete-task'); });
    render(<FinetuneDetail id="delete-task" onDelete={onDelete} onStatusChange={vi.fn()} />);
    await screen.findByText('Delete fixture');
    fireEvent.click(screen.getByRole('button', { name: 'bs:delete' }));
    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledTimes(1));
    expect(within(dialog).getByRole('button', { name: 'Confirm' })).toBeDisabled();
    const failure = new Error('Deletion unavailable');
    await act(async () => { rejectDelete(failure); });
    await waitFor(() => expect(showApiError).toHaveBeenCalledWith(failure));
    expect(screen.getByRole('alertdialog')).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Confirm' })).toBeEnabled());
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(onDelete).toHaveBeenCalledTimes(2);
});
