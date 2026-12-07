import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createContext } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import Users from './Users';

const mocks = vi.hoisted(() => ({ reset: vi.fn() }));
vi.mock('@/contexts/userContext', () => ({ userContext: createContext({ user: { role: 'admin', user_id: 1 } }) }));
vi.mock('@/controllers/API/user', () => ({
    getUserGroupsApi: vi.fn(async () => []), getRolesApi: vi.fn(async () => []),
    getUsersApi: vi.fn(), disableUserApi: vi.fn(),
}));
vi.mock('@/components/bs-comp/selectComponent/useSubjectTable', () => ({
    useSubjectTable: () => ({
        page: 1, pageSize: 20, total: 3, setPage: vi.fn(), reload: vi.fn(), filterData: vi.fn(),
        subjectSearch: { inputProps: {}, retry: vi.fn() },
        data: [
            { id: 1, user_id: 1, user_name: 'RoleSuper', roles: [{ id: 1 }], update_time: '2026-12-07' },
            { id: 2, user_id: 2, user_name: 'RelationSuper', is_global_super: true, roles: [], update_time: '2026-12-07' },
            { id: 3, user_id: 7, user_name: 'Ordinary', roles: [], update_time: '2026-12-07' },
        ],
    }),
}));
vi.mock('@/pages/LoginPage/UserPwdModal', async () => {
    const { forwardRef, useImperativeHandle } = await import('react');
    return {
        default: forwardRef((_props, ref) => {
            useImperativeHandle(ref, () => ({ open: mocks.reset }));
            return null;
        }),
    };
});
vi.mock('./UserRoleModal', () => ({ default: () => null }));
vi.mock('./CreateUser', () => ({ CreateUser: () => null }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('hides every super reset entry while keeping ordinary reset available', async () => {
    render(<Users />);
    for (const name of ['RoleSuper', 'RelationSuper']) {
        const row = screen.getByText(name).closest('tr');
        expect(row).not.toBeNull();
        expect(within(row!).queryByRole('button', { name: 'system.resetPwd' })).not.toBeInTheDocument();
    }
    const ordinary = screen.getByText('Ordinary').closest('tr');
    await userEvent.click(within(ordinary!).getByRole('button', { name: 'system.resetPwd' }));
    expect(mocks.reset).toHaveBeenCalledWith(7);
});
