import request from './request';
import {
  copyLibraryItem, getLibraryDownload, getLibraryTask, listLibrary, removeLibraryItem,
  type LibraryItem,
} from './library';

jest.mock('./request', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() },
}));

const file: LibraryItem = {
  entry_id: 'c_' + 'c'.repeat(32), revision: 'a'.repeat(32),
  name: 'report.docx', source: 'chat', size_bytes: null, modified_at: '2026-10-10T12:00:00Z',
  actions: ['download', 'hide', 'copy'],
};
const base = '/api/v1/workstation/library';
const path = base + '/items/' + file.entry_id;
const signal = new AbortController().signal;
const options = { signal, showError: false, skip403Redirect: true };

it('uses the signed-in scope and forwards the cursor with every list constraint', async () => {
  const filter = { source: 'work', q: '#ledger', order: 'asc' } as const;
  const data = { items: [], history_state: 'partial', next_cursor: 'next' };
  jest.mocked(request.get).mockResolvedValueOnce({ data });
  await expect(listLibrary(filter, 'first', signal)).resolves.toEqual(data);
  expect(request.get).toHaveBeenCalledWith(base + '/items', { ...options, params: { ...filter, limit: 20, cursor: 'first' } });
});

it('requests a new link for the selected revision and preserves signed query bytes', async () => {
  const url = '/bisheng/test?a=1%2B2&b=3%2F4';
  jest.mocked(request.post).mockResolvedValueOnce({ data: { url } });
  await expect(getLibraryDownload(file, signal)).resolves.toBe(window.location.origin + url);
  expect(request.post).toHaveBeenCalledWith(path + '/download-url', { revision: file.revision }, options);
});

it.each(['javascript:alert(0)', 'data:text/html,test', '', null])('refuses an invalid download target %s', async url => {
  jest.mocked(request.post).mockResolvedValueOnce({ data: { url } });
  await expect(getLibraryDownload(file, signal)).rejects.toThrow();
});

it('binds removal to entry id and revision, leaving the source-specific action to the server', async () => {
  await removeLibraryItem(file, 'once', signal);
  expect(request.delete).toHaveBeenCalledWith(path, {
    ...options, headers: { 'If-Match': file.revision, 'Idempotency-Key': 'once' },
  });
});

it('submits the chosen directory once and checks approval without re-submitting', async () => {
  const target = { space_id: 5, parent_id: 77, request_id: 'once' };
  const task = { task_id: 'c_task', status: 'approving' };
  jest.mocked(request.post).mockResolvedValueOnce({ data: task });
  const result = await copyLibraryItem(file, target, signal);
  expect(request.post).toHaveBeenCalledWith(path + '/copies', { ...target, revision: file.revision }, options);
  jest.mocked(request.get).mockResolvedValueOnce({ data: { ...task, status: 'committed' } });
  await expect(getLibraryTask(result.task_id, signal)).resolves.toMatchObject({ status: 'committed' });
  expect(request.get).toHaveBeenCalledWith(base + '/tasks/c_task', options);
  expect(request.post).toHaveBeenCalledTimes(1);
});
