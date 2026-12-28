import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import QasPage from './qas';

const mock = vi.hoisted(() => ({ update: vi.fn(), report: vi.fn(), notice: vi.fn(), refresh: vi.fn(), reload: vi.fn(), status: 0, exportQa: vi.fn(), download: vi.fn() }));
vi.mock('@/controllers/API', () => ({ updateQaStatus: mock.update, deleteQa: vi.fn(), getQaFile: mock.exportQa, getQaList: vi.fn() }));
vi.mock('@/controllers/API/permission', () => ({ checkResourceActionApi: vi.fn().mockResolvedValue({ allowed: true }) }));
vi.mock('@/util/utils', async original => ({ ...await original<typeof import('@/util/utils')>(), downloadFile: mock.download }));
vi.mock('@/controllers/request', () => ({ showApiError: mock.report }));
vi.mock('@bisheng/ui', async (original) => ({ ...await original<typeof import('@bisheng/ui')>(), notification: { open: mock.notice } }));
vi.mock('react-router-dom', async (original) => ({ ...await original<typeof import('react-router-dom')>(), useParams: () => ({ id: '1' }) }));
vi.mock('./components/EditQa', () => ({ EditQa: () => null }));
vi.mock('./components/ImportQa', () => ({ ImportQa: () => null }));
vi.mock('@/util/hook', () => ({ useTable: () => ({
    page: 1, pageSize: 10, total: 1, loading: false, setPage: vi.fn(), search: vi.fn(),
    data: [{ id: 1, question: 'Question', answer: 'Answer', status: mock.status, source: 1, update_time: '2026-10-22T00:00:00' }],
    reload: mock.reload, refreshData: mock.refresh,
}) }));
beforeEach(() => { vi.clearAllMocks(); mock.status = 0; });
afterEach(cleanup);

it('explains that failed QA entries remain editable and offers a recovery step', async () => {
    mock.status = 3;
    render(<MemoryRouter><QasPage /></MemoryRouter>);
    expect(await screen.findByText('qaEnableFailedHint')).toBeVisible();
    expect(screen.getByText('notEnabled')).toBeVisible();
    expect(screen.getByRole('switch')).toBeEnabled();
});

it('keeps the QA failure rollback and delegates the original request error once', async () => {
    const error = new Error('Update failed');
    mock.update.mockRejectedValueOnce(error);
    render(<MemoryRouter><QasPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('switch'));
    await waitFor(() => expect(mock.report).toHaveBeenCalledWith(error));
    expect(mock.refresh).toHaveBeenLastCalledWith(expect.any(Function), { status: 3 });
    expect(mock.notice).not.toHaveBeenCalled();
});

it('retains the named batch partial-failure summary', async () => {
    mock.update.mockRejectedValueOnce(new Error('Item failed'));
    render(<MemoryRouter><QasPage /></MemoryRouter>);
    await screen.findByRole('switch');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    fireEvent.click(await screen.findByRole('button', { name: 'enable' }));
    await waitFor(() => expect(mock.notice).toHaveBeenCalledWith({ type: 'warning', description: 'someItemsFailedToEnable' }));
    expect(mock.reload).toHaveBeenCalled();
});

it('downloads each workbook on the signed object route with distinct names', async () => {
    const urls = ['/object/temporary/one.xlsx?signed=yes', '/object/temporary/two.xlsx?signed=yes'];
    mock.exportQa.mockResolvedValueOnce({ file_list: urls });
    render(<MemoryRouter><QasPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'export' }));
    await waitFor(() => expect(mock.download).toHaveBeenCalledTimes(2));
    expect(mock.download).toHaveBeenNthCalledWith(1, urls[0], expect.stringMatching(/_1\.xlsx$/), mock.report);
    expect(mock.download).toHaveBeenNthCalledWith(2, urls[1], expect.stringMatching(/_2\.xlsx$/), mock.report);
});
