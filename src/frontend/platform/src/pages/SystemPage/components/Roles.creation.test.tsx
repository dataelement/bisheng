import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { toast } from '@bisheng/ui';
import Roles, { useRolesController } from './Roles';

const api = vi.hoisted(() => ({ create: vi.fn(), list: vi.fn(), menu: vi.fn(), update: vi.fn() }));
vi.mock('@/controllers/API/user', () => ({
  createRoleV2Api: api.create,
  getRolesPageApi: api.list,
  updateRoleV2Api: api.update,
  deleteRoleV2Api: vi.fn(),
  getRoleMenuV2Api: api.menu,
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

async function openRoleDialog(action: string) {
  await act(async () => {
    render(<QueryClientProvider client={new QueryClient()}><Roles /></QueryClientProvider>);
  });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: action })); });
  const dialog = within(screen.getByRole('dialog'));
  const menus = dialog.getByRole('region', { name: 'system.menuPermissionSection' });
  expect(dialog.getByText('system.roleScope')).toAppearBefore(menus);
  expect(menus).toAppearBefore(dialog.getByText('system.knowledgeSpaceFileUploadLimit'));
  return dialog;
}

it('explains direct applications, tool management and categories only in the workbench section', async () => {
  const dialog = await openRoleDialog('system.roleCreateTitle');
  const workbench = within(dialog.getByRole('group', { name: 'system.workbenchMenuAuthorization' }));
  for (const [menu, hint] of [
    ['menu.workbenchApps', 'system.workbenchAppsHint'],
    ['menu.capabilities', 'system.workbenchCapabilitiesHint'],
    ['menu.square', 'system.workbenchSquareHint'],
  ]) {
    const row = workbench.getByRole('checkbox', { name: menu }).closest('li')!;
    expect(within(row).getByRole('button', { name: hint })).toBeInTheDocument();
  }
  const note = dialog.getByText('system.workbenchAppsHint');
  expect(note).toAppearBefore(dialog.getByRole('group', { name: 'system.adminMenuAuthorization' }));
  expect(workbench.getByRole('checkbox', { name: 'system.menuApprovalMode' })).not.toBeChecked();
});

it('keeps skill upload independent of Home and clears it with capabilities', async () => {
  const dialog = await openRoleDialog('system.roleCreateTitle');
  const home = dialog.getByRole('checkbox', { name: 'menu.workbenchHome' });
  const row = within(home.closest('li')!);
  const research = row.getByRole('checkbox', { name: 'menu.linsightTaskMode' });
  const tools = dialog.getByRole('checkbox', { name: 'menu.capabilities' });
  const toolsRow = within(tools.closest('li')!);
  const upload = toolsRow.getByRole('checkbox', { name: 'menu.uploadPersonalSkill' });
  expect(toolsRow.getByRole('button', { name: 'system.workbenchSkillUploadHint' })).toBeInTheDocument();
  expect(research).toBeChecked();
  expect(upload).toBeChecked();
  fireEvent.click(research);
  expect(upload).toBeChecked();
  fireEvent.click(research);
  fireEvent.click(home);
  expect(upload).toBeChecked();
  fireEvent.click(tools);
  expect(upload).not.toBeChecked();
  expect(upload).toBeDisabled();
  expect(research).not.toBeChecked();
  fireEvent.click(home);
  fireEvent.click(tools);
  expect(upload).not.toBeChecked();
  fireEvent.click(upload);
  expect(upload).toBeChecked();
  expect(research).not.toBeChecked();
  fireEvent.click(dialog.getByRole('checkbox', { name: /menu.workspace/ }));
  expect(home).not.toBeChecked();
  expect(upload).not.toBeChecked();
  expect(upload).toBeDisabled();
});

it('saves the quota and reopens with upload off and deep research still on', async () => {
  const role = { id: 24, role_name: 'Editor', quota_config: { knowledge_space_file: 25 } };
  api.list.mockResolvedValue({ data: [role], total: 1 });
  api.menu.mockResolvedValueOnce(['workstation', 'home', 'capabilities', 'linsight_task_mode', 'upload_personal_skill']);
  const dialog = await openRoleDialog('edit');
  const upload = dialog.getByRole('checkbox', { name: 'menu.uploadPersonalSkill' });
  expect(upload).toBeChecked();
  fireEvent.click(upload);
  fireEvent.change(dialog.getByDisplayValue('25'), { target: { value: '30' } });
  api.update.mockImplementationOnce((_id, payload) => {
    api.list.mockResolvedValueOnce({ data: [{ ...role, ...payload }], total: 1 });
    api.menu.mockResolvedValueOnce(payload.menu_ids);
  });
  await act(async () => { fireEvent.click(dialog.getByRole('button', { name: 'save' })); });
  expect(api.update).toHaveBeenCalledWith(role.id, expect.objectContaining({
    menu_ids: ['workstation', 'home', 'capabilities', 'linsight_task_mode'],
    quota_config: expect.objectContaining({ knowledge_space_file: 30 }),
  }));
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'edit' })); });
  expect(screen.getByDisplayValue('30')).toBeInTheDocument();
  const reopened = screen.getByRole('checkbox', { name: 'menu.uploadPersonalSkill' });
  expect(reopened).toBeEnabled();
  expect(reopened).not.toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'menu.linsightTaskMode' })).toBeChecked();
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
