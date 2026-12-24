import { act, fireEvent, render, screen } from '@testing-library/react';
import { listKnowledgeFolders } from '~/api/knowledge';
import { KnowledgeFolderTree } from './KnowledgeFolderTree';

jest.mock('~/api/knowledge', () => ({ listKnowledgeFolders: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/utils', () => ({ cn: (...classes: string[]) => classes.filter(Boolean).join(' ') }));
jest.mock('../hooks/useFileManager', () => ({ KNOWLEDGE_SPACE_FILES_REFRESH_EVENT: 'refresh-tree' }));

const folders = (id: number, file_name: string) => ({
  items: [{ id, file_name, file_type: 0 as const, file_size: null }], total: 1,
});

it('delays only the new branch and keeps it closed if the request finishes after collapse', async () => {
  let finish!: () => void;
  jest.mocked(listKnowledgeFolders)
    .mockResolvedValueOnce(folders(1, 'Parent'))
    .mockImplementationOnce(() => new Promise(resolve => { finish = () => resolve(folders(2, 'Child')); }));
  const { container } = render(<KnowledgeFolderTree knowledgeId="7" onSelectFolder={jest.fn()} />);
  const expand = await screen.findByRole('button', { name: 'Expand folder' });
  jest.useFakeTimers();
  try {
    fireEvent.click(expand);
    act(() => jest.advanceTimersByTime(299));
    expect(screen.queryByRole('status')).toBeNull();
    act(() => jest.advanceTimersByTime(1));
    expect(screen.getByRole('status')).toHaveAccessibleName('com_list_loading');
    expect(container.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(6);
    expect(expand).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(expand);
    expect(screen.queryByRole('status')).toBeNull();
    await act(async () => finish());
    expect(expand).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Child')).toBeNull();
    fireEvent.click(expand);
    expect(screen.getAllByRole('button')).toHaveLength(2);
    expect(listKnowledgeFolders).toHaveBeenCalledTimes(2);
  } finally {
    jest.useRealTimers();
  }
});

it('keeps leaves selectable and stops refreshing descendants when a branch becomes a leaf', async () => {
  const parent = (has_child_folders: boolean) => ({
    items: [{ ...folders(1, 'Parent').items[0], has_child_folders }], total: 1,
  });
  const list = jest.mocked(listKnowledgeFolders).mockClear();
  list.mockResolvedValueOnce(parent(true)).mockResolvedValueOnce(folders(2, 'Child'))
    .mockResolvedValueOnce(parent(false)).mockResolvedValueOnce(parent(true));
  const select = jest.fn();
  render(<KnowledgeFolderTree knowledgeId="7" onSelectFolder={select} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Expand folder' }));
  await screen.findAllByText('Child');
  await act(async () => { window.dispatchEvent(new CustomEvent('refresh-tree')); });
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.queryByText('Child')).toBeNull();
  fireEvent.click(screen.getAllByText('Parent')[0]);
  expect(select).toHaveBeenCalledWith({ id: '1', name: 'Parent' });
  expect(list).toHaveBeenCalledTimes(3);
  await act(async () => { window.dispatchEvent(new CustomEvent('refresh-tree')); });
  expect(screen.getByRole('button', { name: 'Expand folder' })).toHaveAttribute('aria-expanded', 'false');
});
