import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createContext } from 'react';
import type { DepartmentMemberEditForm } from '@/controllers/API/department';
import type { DepartmentMember } from '@/types/api/department';
import { OrganizationMemberEditDialog } from './OrganizationMemberEditDialog';

const mocks = vi.hoisted(() => ({
  load: vi.fn(), edit: vi.fn(), confirm: vi.fn(), error: vi.fn(), notify: vi.fn(),
  t: (key: string) => key,
  operator: { user_id: 0, role: 'user', is_global_super: false },
}));
vi.mock('@/contexts/userContext', () => ({ userContext: createContext({ user: mocks.operator }) }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('@/controllers/API/department', () => ({
  getDepartmentMemberEditFormApi: mocks.load,
  applyDepartmentMemberEditApi: mocks.edit,
  getDepartmentAssignableRolesApi: vi.fn(async () => []),
  checkDepartmentMemberDeleteApi: vi.fn(), deleteDepartmentLocalMemberApi: vi.fn(),
}));
vi.mock('@/controllers/request', () => ({ showApiError: mocks.error, handleUiRequest: (callback: unknown) => callback }));
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({ bsConfirm: mocks.confirm }));
vi.mock('@/components/bs-comp/department/TreeDepartmentSelect', () => ({ TreeDepartmentSelect: () => null }));
vi.mock('@bisheng/ui', async importOriginal => ({
  ...(await importOriginal<typeof import('@bisheng/ui')>()), notification: { open: mocks.notify },
}));

const member: DepartmentMember = {
  user_id: 887, user_name: 'gzx102', external_id: 'gzx102', person_id: 'gzx102', department_id: 314,
  is_primary: 1, source: 'local', create_time: '2026-11-10', enabled: true, user_groups: [],
  roles: [{ id: 39, role_name: '0223' }, { id: 170, role_name: 'Global role' }],
};
const form = (): DepartmentMemberEditForm => ({
  edit_mode: 'local_primary', policy_editable: true,
  user: { user_id: 887, user_name: 'gzx102', person_id: 'gzx102', source: 'local' },
  context: { dept_id: 'dept-314', name: 'Department', is_primary: 1 },
  primary_department: { id: 314, dept_id: 'dept-314', name: 'Department', role_ids: [170] },
  can_change_primary: false, affiliate_rows: [],
  assignable_roles_catalog: { 'dept-314': [{ id: 170, role_name: 'Global role' }] },
  assigned_roles: [
    { id: 39, role_name: '0223', scope: 'other_tenant', department_scoped: false, assignable: false, revocable: true },
    { id: 170, role_name: 'Global role', scope: 'global', department_scoped: false, assignable: true, revocable: true },
  ],
  context_role_ids: [170], manageable_groups: [], current_group_ids: [], locked_group_ids: [],
});
type Confirmation = { onOk: (close: () => void) => Promise<unknown>; signal: AbortSignal };
const open = async (changes: Partial<DepartmentMember> = {}) => {
  const callbacks = { onClose: vi.fn(), onSaved: vi.fn() };
  const rendered = render(<OrganizationMemberEditDialog open deptId="dept-314" member={{ ...member, ...changes }} {...callbacks} />);
  await screen.findByText('0223');
  return { ...callbacks, ...rendered };
};
const remove = () => fireEvent.click(screen.getByRole('button', { name: 'bs:department.removeAssignedRole' }));
const save = () => fireEvent.click(screen.getByRole('button', { name: 'save' }));

beforeEach(() => {
  vi.clearAllMocks();
  Object.assign(mocks.operator, { user_id: 0, role: 'user', is_global_super: false });
  mocks.load.mockResolvedValue(form());
  mocks.edit.mockResolvedValue(undefined);
});
afterEach(cleanup);

it.each([
  { is_global_super: true },
  { roles: [{ id: 1, role_name: 'Super' }] },
  {},
])('keeps deletion unavailable while a super edits themselves: %j', async changes => {
  Object.assign(mocks.operator, { user_id: 887, role: 'admin', is_global_super: true });
  await open(changes);
  expect(screen.queryByRole('button', { name: 'bs:department.deleteLocalMember' })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('accountIdentity.nickname'), { target: { value: 'SelfName' } });
  save();
  await waitFor(() => expect(mocks.edit).toHaveBeenCalledWith('dept-314', 887, expect.objectContaining({ user_name: 'SelfName' })));
});

it('shows the existing private role and preserves it when saving other fields', async () => {
  await open();
  expect(screen.getByText('bs:department.assignedRoleScope.other_tenant')).toBeVisible();
  expect(screen.getByText('bs:department.assignedRoleNotAssignable')).toBeVisible();
  expect(screen.getByText('bs:department.retainedRolesHint')).toBeVisible();
  fireEvent.change(screen.getByLabelText('accountIdentity.nickname'), { target: { value: 'NewName' } });
  save();
  await waitFor(() => expect(mocks.edit).toHaveBeenCalledTimes(1));
  expect(mocks.edit.mock.calls[0][2]).toMatchObject({ user_name: 'NewName', primary_role_ids: [170] });
  expect(mocks.edit.mock.calls[0][2]).not.toHaveProperty('revoke_role_ids');
  expect(mocks.confirm).not.toHaveBeenCalled();
});

it('stages an explicit removal and submits it only after save confirmation', async () => {
  const callbacks = await open();
  remove();
  expect(screen.getByText('bs:department.assignedRolePendingRemoval')).toBeVisible();
  expect(mocks.edit).not.toHaveBeenCalled();
  save();
  expect(mocks.confirm).toHaveBeenCalledTimes(1);
  expect(mocks.edit).not.toHaveBeenCalled();
  const confirmation = mocks.confirm.mock.calls[0][0] as Confirmation;
  const close = vi.fn();
  await act(async () => { await confirmation.onOk(close); });
  expect(mocks.edit).toHaveBeenCalledWith('dept-314', 887, expect.objectContaining({ primary_role_ids: [170], revoke_role_ids: [39] }));
  expect(callbacks.onSaved).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
});

it('undoes a staged removal without issuing a revocation', async () => {
  await open();
  remove();
  fireEvent.click(screen.getByRole('button', { name: 'bs:department.undoAssignedRoleRemoval' }));
  expect(screen.getByText('bs:department.assignedRoleNotAssignable')).toBeVisible();
  save();
  await waitFor(() => expect(mocks.edit).toHaveBeenCalledTimes(1));
  expect(mocks.edit.mock.calls[0][2]).not.toHaveProperty('revoke_role_ids');
  expect(mocks.confirm).not.toHaveBeenCalled();
});

it('keeps the staged removal and confirmation open when saving fails', async () => {
  mocks.edit.mockRejectedValueOnce(new Error('save failed'));
  const callbacks = await open();
  remove(); save();
  const confirmation = mocks.confirm.mock.calls[0][0] as Confirmation;
  const close = vi.fn();
  await act(async () => { await confirmation.onOk(close); });
  expect(close).not.toHaveBeenCalled();
  expect(callbacks.onSaved).not.toHaveBeenCalled();
  expect(screen.getByText('bs:department.assignedRolePendingRemoval')).toBeVisible();
  expect(mocks.error).toHaveBeenCalledOnce();
  await act(async () => { await confirmation.onOk(close); });
  expect(callbacks.onSaved).toHaveBeenCalledOnce();
});

it('invalidates an old confirmation when the edited member changes', async () => {
  const callbacks = await open();
  remove(); save();
  const confirmation = mocks.confirm.mock.calls[0][0] as Confirmation;
  const second = { ...member, user_id: 888, user_name: 'gzx103' };
  const secondForm = form();
  secondForm.user = { ...secondForm.user, user_id: 888, user_name: 'gzx103' };
  mocks.load.mockResolvedValueOnce(secondForm);
  callbacks.rerender(<OrganizationMemberEditDialog open deptId="dept-314" member={second} onClose={callbacks.onClose} onSaved={callbacks.onSaved} />);
  await waitFor(() => expect(screen.getByLabelText('accountIdentity.nickname')).toHaveValue('gzx103'));
  expect(confirmation.signal.aborted).toBe(true);
  await act(async () => { await confirmation.onOk(vi.fn()); });
  expect(mocks.edit).not.toHaveBeenCalled();
  save();
  await waitFor(() => expect(mocks.edit).toHaveBeenCalledWith('dept-314', 888, expect.not.objectContaining({ revoke_role_ids: [39] })));
});

it('shows retained roles as read-only when revocation is not permitted', async () => {
  const readonly = form();
  readonly.assigned_roles![0].revocable = false;
  mocks.load.mockResolvedValueOnce(readonly);
  await open();
  expect(screen.getByText('bs:department.assignedRoleRevokeReadonly')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'bs:department.removeAssignedRole' })).not.toBeInTheDocument();
});
