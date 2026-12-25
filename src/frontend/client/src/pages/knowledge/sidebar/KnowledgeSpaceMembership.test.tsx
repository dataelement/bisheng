import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import KnowledgeSpaceCardItem from './KnowledgeSpaceCardItem';

const mockConfirm = jest.fn().mockResolvedValue(true);
jest.mock('~/Providers', () => ({ useConfirm: () => mockConfirm }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('@bisheng/ui', () => ({
  Dropdown: ({ menu, children, open }: { menu: React.ReactNode; children: React.ReactNode; open?: boolean }) => <>{children}{open === false ? null : menu}</>,
  DropdownItem: ({ onSelect, children, danger }: { onSelect: () => void; children: React.ReactNode; danger?: boolean }) => <button data-danger={danger} onClick={onSelect}>{children}</button>,
  DropdownSeparator: () => null,
}));
jest.mock('../knowledgeUtils', () => ({ formatTimeCard: () => '' }));
jest.mock('~/components/illustrations', () => ({ KnowledgeSpaceIcon: () => null }));
jest.mock('~/components/ActionMenu', () => ({ ActionMenuLoadingRow: () => null }));
jest.mock('~/mock/demo/DemoTag', () => ({ DemoTag: () => null }));

it('keeps the joined admin action, confirmation and request on leave', async () => {
  const onDelete = jest.fn();
  const onLeave = jest.fn();
  render(<KnowledgeSpaceCardItem space={{ id: 'space', name: 'Joined' } as never} type="joined" isActive={false}
    canDeleteSpace onSelect={jest.fn()} onDelete={onDelete} onLeave={onLeave} onPin={jest.fn()} />);
  fireEvent.click(screen.getByText('com_knowledge.exit_space_short'));
  await waitFor(() => expect(onLeave).toHaveBeenCalledWith('space'));
  expect(onDelete).not.toHaveBeenCalled();
  expect(mockConfirm).toHaveBeenLastCalledWith(expect.objectContaining({
    description: 'com_knowledge.confirm_exit_space', confirmText: 'com_knowledge.exit',
  }));
});

it('keeps real deletion destructive and sends only the delete action', async () => {
  const onDelete = jest.fn();
  const onLeave = jest.fn();
  render(<KnowledgeSpaceCardItem space={{ id: 'space', name: 'Created' } as never} type="created" isActive={false}
    canDeleteSpace onSelect={jest.fn()} onDelete={onDelete} onLeave={onLeave} onPin={jest.fn()} />);
  const deleteAction = screen.getByText('com_knowledge.delete_space');
  expect(deleteAction).toHaveAttribute('data-danger', 'true');
  fireEvent.click(deleteAction);
  await waitFor(() => expect(onDelete).toHaveBeenCalledWith('space'));
  expect(onLeave).not.toHaveBeenCalled();
  // Reference-aware confirmation belongs to the deletion owner, not the menu item.
  expect(mockConfirm).not.toHaveBeenCalled();
});
