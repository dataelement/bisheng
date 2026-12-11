import { RouteDialog } from '@/pages/ApprovalPage/RouteDialog';
import { render, screen, waitFor } from '@/test/test-utils';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/controllers/API/user', () => ({
  getRolesApi: vi.fn(async () => []),
  getUsersApi: vi.fn(async () => ({ data: [{ user_id: 7, user_name: 'alice' }], total: 1 })),
}));

const fields = ['applicant_role', 'applicant_user'];

describe('pass route must name who is exempt (app publish, F004)', () => {
  it('blocks saving an unconditional pass route and explains why', async () => {
    const onConfirm = vi.fn();
    render(<RouteDialog open initial={{ route_name: 'Auto', route_type: 'pass' }} flows={[]} conditionFields={fields}
      passRequiresCondition onClose={vi.fn()} onConfirm={onConfirm} />);
    expect(screen.getByText('approvalPage.routeTypePassNeedsCondition')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'approvalPage.save' })).toBeDisabled();
  });

  it('blocks a pass route for every regular user', async () => {
    render(<RouteDialog open initial={{ route_name: 'Auto', route_type: 'pass', match_config: { field: 'applicant_role', value: 'regular_user' } }}
      flows={[]} conditionFields={fields} passRequiresCondition onClose={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'approvalPage.save' })).toBeDisabled();
  });

  it('saves a pass route that names applicant accounts', async () => {
    const onConfirm = vi.fn();
    render(<RouteDialog open initial={{ route_name: 'Auto', route_type: 'pass', match_config: { field: 'applicant_user' } }}
      flows={[]} conditionFields={fields} passRequiresCondition onClose={vi.fn()} onConfirm={onConfirm} />);
    const save = screen.getByRole('button', { name: 'approvalPage.save' });
    expect(save).toBeDisabled();
    await userEvent.click(await screen.findByRole('checkbox', { name: 'alice' }));
    await userEvent.click(save);
    await waitFor(() => expect(onConfirm).toHaveBeenCalledWith({
      route_name: 'Auto', route_type: 'pass', flow_definition_id: null,
      match_config: { field: 'applicant_user', user_ids: [7], user_names: ['alice'] },
    }));
  });

  it('keeps an unconditional pass route for scenarios without the requirement', async () => {
    render(<RouteDialog open initial={{ route_name: 'Auto', route_type: 'pass' }} flows={[]} conditionFields={fields}
      onClose={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.queryByText('approvalPage.routeTypePassNeedsCondition')).toBeNull();
    expect(screen.getByRole('button', { name: 'approvalPage.save' })).toBeEnabled();
  });
});
