import { conditionLabel } from '@/pages/ApprovalPage/approvalMetadata';
import { RouteDialog } from '@/pages/ApprovalPage/RouteDialog';
import { render, screen, selectOption, waitFor } from '@/test/test-utils';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/controllers/API/user', () => ({
  getRolesApi: vi.fn(async () => [
    { id: 2, role_name: 'Default member' },
    { id: 20, role_name: 'Publisher' },
  ]),
  getUsersApi: vi.fn(async () => ({ data: [{ user_id: 7, user_name: 'alice' }], total: 1 })),
}));

const appOptions = vi.hoisted(() => vi.fn());
vi.mock('@/controllers/API/approval', () => ({ getApprovalAppOptionsApi: appOptions }));
beforeEach(() => {
  appOptions.mockReset().mockResolvedValue({
    data: [{ id: 'a1', name: 'Sales', slug: 'sales' }, { id: 'a2', name: 'Sales', slug: 'sales-2' }], total: 2,
  });
});

const APPS = { field: 'publish_app', app_ids: ['a1'], app_names: ['Sales'] };
const ALICE = { field: 'applicant_user', user_ids: [7], user_names: ['alice'] };
const fields = ['applicant_role', 'applicant_user'];

it.each(['capabilities', 'square'])('selects and labels the independent %s menu in an approval branch', async (value) => {
  const onConfirm = vi.fn();
  render(<RouteDialog open initial={{ route_name: 'Navigation', route_type: 'pass', match_config: { field: 'menu_key' } }}
    flows={[]} conditionFields={['menu_key']} onClose={vi.fn()} onConfirm={onConfirm} />);
  await selectOption('approvalPage.condition.menu_key', `menu.${value}`);
  await userEvent.click(screen.getByRole('button', { name: 'approvalPage.save' }));
  const expected = { field: 'menu_key', value };
  expect(onConfirm).toHaveBeenCalledWith(expect.objectContaining({ match_config: expected }));
  expect(conditionLabel(expected, key => key)).toBe(`approvalPage.condition.menu_key = menu.${value}`);
});

describe('pass route must name who is exempt (app publish, F004)', () => {
  it('blocks saving an unconditional pass route and explains why', async () => {
    const onConfirm = vi.fn();
    render(<RouteDialog open initial={{ route_name: 'Auto', route_type: 'pass' }} flows={[]} conditionFields={fields}
      passRequiresCondition onClose={vi.fn()} onConfirm={onConfirm} />);
    expect(screen.getByText('approvalPage.routeTypePassNeedsCondition')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'approvalPage.save' })).toBeDisabled();
  });

  it.each([
    { field: 'applicant_role', value: 'regular_user' },
    { field: 'applicant_role', value: 'role_2' },
    { field: 'applicant_role', value: 'role_x' },
    { field: 'menu_key', value: 'board' },
  ])('blocks an existing pass route with $field=$value', (match_config) => {
    render(<RouteDialog open initial={{ id: 1, route_name: 'Auto', route_type: 'pass', match_config }}
      flows={[]} conditionFields={fields} passRequiresCondition onClose={vi.fn()} onConfirm={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'approvalPage.save' })).toBeDisabled();
    expect(screen.getByText('approvalPage.routeTypePassNeedsCondition')).toBeInTheDocument();
  });

  it('blocks the built-in default role from the real role picker, not other roles', async () => {
    const onConfirm = vi.fn();
    render(<RouteDialog open initial={{ route_name: 'Auto', route_type: 'pass', match_config: { field: 'applicant_role' } }}
      flows={[]} conditionFields={fields} passRequiresCondition onClose={vi.fn()} onConfirm={onConfirm} />);
    const save = screen.getByRole('button', { name: 'approvalPage.save' });
    await selectOption('approvalPage.condition.applicant_role', 'Default member');
    expect(save).toBeDisabled();
    expect(screen.getByText('approvalPage.routeTypePassNeedsCondition')).toBeInTheDocument();
    await selectOption('approvalPage.condition.applicant_role', 'Publisher');
    expect(save).toBeEnabled();
    await userEvent.click(save);
    expect(onConfirm).toHaveBeenCalledWith(expect.objectContaining({
      match_config: { field: 'applicant_role', value: 'role_20' },
    }));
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

describe('app condition and combined conditions (F009)', () => {
  const appFields = [...fields, 'publish_app'];
  const open = (match_config: object, onConfirm = vi.fn(), passRequiresCondition = true) => {
    render(<RouteDialog open initial={{ id: 1, route_name: 'Auto', route_type: 'pass', match_config }} flows={[]}
      conditionFields={appFields} passRequiresCondition={passRequiresCondition} onClose={vi.fn()} onConfirm={onConfirm} />);
    return onConfirm;
  };
  const save = () => screen.getByRole('button', { name: 'approvalPage.save' });
  const saved = (onConfirm: ReturnType<typeof vi.fn>) => onConfirm.mock.calls[0][0].match_config;

  it('saves an exemption that only names an app, told apart by path', async () => {
    const onConfirm = open({});
    await selectOption('approvalPage.matchConditionHint', 'approvalPage.condition.publish_app');
    expect(save()).toBeDisabled();
    expect(screen.getByText('approvalPage.selectAppsWarning')).toBeInTheDocument();
    await selectOption('approvalPage.searchApps', 'Sales (sales-2)');
    await userEvent.click(save());
    expect(saved(onConfirm)).toEqual({ field: 'publish_app', app_ids: ['a2'], app_names: ['Sales'] });
  });

  it('adds a second condition, offers each field once, and saves both', async () => {
    const onConfirm = open(APPS);
    await userEvent.click(screen.getByRole('button', { name: 'approvalPage.addCondition' }));
    expect(screen.getByText('approvalPage.allConditionsHint')).toBeInTheDocument();
    expect(save()).toBeDisabled();
    await selectOption('approvalPage.matchConditionHint 2', 'approvalPage.condition.applicant_user');
    await userEvent.click(await screen.findByRole('checkbox', { name: 'alice' }));
    await userEvent.click(screen.getByLabelText('approvalPage.matchConditionHint 2'));
    expect(screen.queryByRole('option', { name: 'approvalPage.condition.publish_app' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'approvalPage.noCondition' })).toBeNull();
    await userEvent.keyboard('{Escape}');
    await userEvent.click(save());
    expect(saved(onConfirm)).toEqual({ field: 'all_of', conditions: [APPS, ALICE] });
  });

  it('shows a saved combination and returns to the single format after removing one', async () => {
    const onConfirm = open({ field: 'all_of', conditions: [APPS, ALICE] });
    expect(screen.getByLabelText('approvalPage.matchConditionHint 2')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'approvalPage.removeCondition' }));
    await userEvent.click(save());
    expect(saved(onConfirm)).toEqual(ALICE);
  });

  it('keeps a saved app that the search no longer returns', async () => {
    appOptions.mockResolvedValue({ data: [], total: 0 });
    const onConfirm = open({ field: 'publish_app', app_ids: ['gone'], app_names: ['Old app'] });
    expect(screen.getAllByText('Old app').length).toBeGreaterThan(0);
    await userEvent.click(save());
    expect(saved(onConfirm)).toEqual({ field: 'publish_app', app_ids: ['gone'], app_names: ['Old app'] });
  });

  it('accepts a combination with the default role only when another condition limits it', () => {
    open({ field: 'all_of', conditions: [{ field: 'applicant_role', value: 'role_2' }, APPS] });
    expect(save()).toBeEnabled();
  });

  it('blocks a combination in which nothing limits the exemption', () => {
    open({ field: 'all_of', conditions: [{ field: 'applicant_role', value: 'role_2' }, { field: 'menu_key', value: 'board' }] });
    expect(save()).toBeDisabled();
    expect(screen.getByText('approvalPage.routeTypePassNeedsCondition')).toBeInTheDocument();
  });

  it('labels every condition in the branch list', () => {
    const t = (key: string, opts?: Record<string, string>) => (opts?.count ? `${key}:${opts.count}` : key);
    expect(conditionLabel({ field: 'all_of', conditions: [
      { field: 'publish_app', app_ids: ['1', '2', '3', '4'], app_names: ['A', 'B', 'C', 'D'] }, ALICE,
    ] }, t)).toBe('approvalPage.condition.publish_app = A, B, C approvalPage.andMoreApps:4 approvalPage.conditionAnd approvalPage.condition.applicant_user = alice');
  });
});
