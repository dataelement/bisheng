import { notification } from '@bisheng/ui';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { createUserGroupV2, updateUserGroupV2 } from '@/controllers/API/userGroups';
import EditUserGroup from './EditUserGroup';

vi.mock('@/controllers/API/userGroups', () => ({
    createUserGroupV2: vi.fn(),
    updateUserGroupV2: vi.fn(),
    getAllUserGroupMembersV2: async () => [],
    syncUserGroupMembersV2: vi.fn(),
}));
vi.mock('@/components/bs-comp/selectComponent/Users', () => ({ default: () => null }));
vi.mock('@/contexts/userContext', async () => ({
    userContext: (await import('react')).createContext({ user: null }),
}));

afterEach(() => vi.restoreAllMocks());

it.each([
    { mode: 'creating', data: {} as Record<string, never> },
    { mode: 'editing', data: { id: 1, group_name: 'Original', visibility: 'private' } },
])('keeps a duplicate name in the field when $mode a group', async ({ data }) => {
    const duplicate = { id: 2, group_name: 'Existing group', visibility: 'public' };
    const onChange = vi.fn();
    const notice = vi.spyOn(notification, 'open');
    render(<EditUserGroup data={data} onBeforeChange={() => duplicate} onChange={onChange} />);

    const name = await screen.findByPlaceholderText('system.userGroupName');
    fireEvent.change(name, { target: { value: duplicate.group_name } });
    fireEvent.click(screen.getByRole('button', { name: 'save' }));

    expect(notice).toHaveBeenCalledWith(expect.objectContaining({
        type: 'error', description: 'system.groupNameExists',
    }));
    expect(name).toHaveValue(duplicate.group_name);
    expect(createUserGroupV2).not.toHaveBeenCalled();
    expect(updateUserGroupV2).not.toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();
});
