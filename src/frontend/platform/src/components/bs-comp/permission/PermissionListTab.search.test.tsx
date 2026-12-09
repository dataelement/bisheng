import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ResourcePermissionContext } from '@/controllers/API/permission';
import { PermissionListTab } from './PermissionListTab';

const mocks = vi.hoisted(() => ({ roster: vi.fn(), t: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('@/controllers/API/permission', () => ({
  getResourcePermissionGrantsApi: mocks.roster,
  getGrantablePermissionModelsApi: vi.fn(async () => []),
  getMyResourcePermissionsApi: vi.fn(), mutateResourceGrantsApi: vi.fn(),
}));
const context: ResourcePermissionContext = {
  mode: 'CUSTOM', parent_type: null, parent_id: null, resource_version: 1,
  catalog_release_id: 1, projection_state: 'CURRENT', can_manage_permission: true,
};
const empty = { data: [], page_size: 50, has_more: false, next_cursor: null };
const open = async () => {
  const result = render(<PermissionListTab resourceType="knowledge_library" resourceId="1" context={context} />);
  await act(async () => { await Promise.resolve(); });
  mocks.roster.mockClear();
  const input = screen.getByRole('searchbox');
  input.focus();
  return { ...result, input };
};
const advance = async (ms = 350) => { await act(async () => { vi.advanceTimersByTime(ms); }); };

beforeEach(() => {
  vi.useFakeTimers();
  mocks.roster.mockReset().mockResolvedValue(empty);
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

it('waits for Chinese composition to finish before searching the committed name', async () => {
  const { input } = await open();
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: 'wang' } });
  await advance(1000);
  expect(mocks.roster).not.toHaveBeenCalled();
  expect(screen.getByRole('searchbox')).toBe(input);
  expect(input).toHaveFocus();
  const committed = String.fromCodePoint(0x738b, 0x5c0f, 0x660e);
  fireEvent.change(input, { target: { value: committed } });
  fireEvent.compositionEnd(input, { data: committed });
  await advance();
  expect(mocks.roster).toHaveBeenCalledTimes(1);
  expect(mocks.roster).toHaveBeenLastCalledWith('knowledge_library', '1', expect.objectContaining({ keyword: committed }));
});

it('cancels a pending draft search when composition starts', async () => {
  const { input } = await open();
  fireEvent.change(input, { target: { value: 'w' } });
  await advance(200);
  fireEvent.compositionStart(input);
  await advance(1000);
  expect(mocks.roster).not.toHaveBeenCalled();
});

it('keeps the input and focus while search requests are pending', async () => {
  let finish!: (value: typeof empty) => void;
  mocks.roster.mockResolvedValueOnce(empty).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const { input } = await open();
  fireEvent.change(input, { target: { value: 'Alice' } });
  await advance();
  expect(mocks.roster).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('searchbox')).toBe(input);
  expect(input).toHaveFocus();
  expect(input).toHaveValue('Alice');
  fireEvent.change(input, { target: { value: 'Alice Smith' } });
  await advance();
  expect(mocks.roster).toHaveBeenLastCalledWith('knowledge_library', '1', expect.objectContaining({ keyword: 'Alice Smith' }));
  await act(async () => { finish(empty); });
  expect(input).toHaveFocus();
  expect(input).toHaveValue('Alice Smith');
});

it('retains the input after a failed search and allows the next query', async () => {
  const { input } = await open();
  mocks.roster.mockRejectedValueOnce(new Error('roster unavailable'));
  fireEvent.change(input, { target: { value: 'Alice' } });
  await advance();
  expect(screen.getByText('roster.loadFailed')).toBeVisible();
  expect(screen.getByRole('searchbox')).toBe(input);
  expect(input).toHaveFocus();
  fireEvent.change(input, { target: { value: 'Bob' } });
  await advance();
  expect(mocks.roster).toHaveBeenLastCalledWith('knowledge_library', '1', expect.objectContaining({ keyword: 'Bob' }));
  expect(screen.queryByText('roster.loadFailed')).not.toBeInTheDocument();
});

it('resets composition when the roster switches to another subject type', async () => {
  const { input, rerender } = await open();
  fireEvent.compositionStart(input);
  fireEvent.change(input, { target: { value: 'wang' } });
  rerender(<PermissionListTab resourceType="knowledge_library" resourceId="1" context={context} fixedSubjectType="department" />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.getByRole('searchbox')).toHaveValue('');
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Sales' } });
  await advance();
  expect(mocks.roster).toHaveBeenLastCalledWith('knowledge_library', '1', expect.objectContaining({ keyword: 'Sales', subject_type: 'department' }));
});
