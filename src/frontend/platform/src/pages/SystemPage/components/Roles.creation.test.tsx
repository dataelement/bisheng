import { act, render, renderHook, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { toast } from '@bisheng/ui';
import Roles, { useRolesController } from './Roles';

const api = vi.hoisted(() => ({ create: vi.fn(), list: vi.fn(), update: vi.fn() }));
vi.mock('@/controllers/API/user', () => ({
  createRoleV2Api: api.create,
  getRolesPageApi: api.list,
  updateRoleV2Api: api.update,
  deleteRoleV2Api: vi.fn(),
  getRoleMenuV2Api: vi.fn().mockResolvedValue([]),
}));
vi.mock('@/controllers/API/department', () => ({ getDepartmentChildrenApi: vi.fn().mockResolvedValue([]) }));
vi.mock('@/contexts/userContext', async () => {
  const { createContext } = await import('react');
  return { userContext: createContext({ user: { role: 'admin' } }) };
});
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({ bsConfirm: vi.fn() }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
vi.mock('@bisheng/ui', async (importOriginal) => ({
  ...await importOriginal<typeof import('@bisheng/ui')>(),
  toast: { show: vi.fn() },
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ data: [], total: 0 });
  api.create.mockResolvedValue({ id: 24 });
});

it('shows the role table headers without column resize handles', async () => {
  await act(async () => { render(<Roles />); });
  const table = within(screen.getByRole('table', { name: 'catalog.menuRoles' }));

  expect(table.getAllByRole('columnheader')).toHaveLength(10);
  expect(table.queryAllByRole('separator', { name: 'system.columnResizeHint' })).toHaveLength(0);
});

it.each(['tenant', 'global'] as const)('submits an explicit %s type while keeping edits separate', async kind => {
  const { result } = renderHook(() => useRolesController());
  await act(async () => { result.current.openCreate(); });
  expect(result.current.roleType).toBe('tenant');
  await act(async () => {
    result.current.setRoleName(' New role ');
    if (kind === 'global') result.current.setRoleType('global');
  });
  await act(async () => { await result.current.submitRole(); });
  expect(api.create).toHaveBeenCalledWith(expect.objectContaining({ role_name: 'New role', role_type: kind }));
  expect(api.update).not.toHaveBeenCalled();
});

it('tells the user when the role name is blank instead of failing silently', async () => {
  const { result } = renderHook(() => useRolesController());
  await act(async () => { result.current.openCreate(); });
  await act(async () => { result.current.setRoleName('   '); });
  await act(async () => { await result.current.submitRole(); });
  expect(toast.show).toHaveBeenCalledWith({ type: 'error', message: 'system.roleNameRequired' });
  expect(api.create).not.toHaveBeenCalled();
});
