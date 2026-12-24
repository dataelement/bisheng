import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DropdownMenu, DropdownMenuContent } from '~/components/ui';
import { SkillMenuPanel } from '../SkillMenuPanel';
import type { SkillRecord } from '../types';
import type { TaskModeSkill } from '~/store/linsight';

const personal: SkillRecord = {
  id: 7, name: 'pdf', displayName: 'Fixture2151221516', description: 'Fixture2001020154299923034024456382713582826126', source: 'personal',
  enabled: true, contentHash: 'abc', bundleMissing: false, updatedAt: '', preview: '', files: [],
};
const enterprise: SkillRecord = {
  id: 9, name: 'enterprise-pdf', displayName: 'Fixture2151221516 Enterprise', description: 'Fixture2022519994299923034024456382713582826126', source: 'platform',
  enabled: true, contentHash: 'def', bundleMissing: false, updatedAt: '', preview: '', files: [],
};
const mockNavigate = jest.fn();
const mockRows = { current: [personal, enterprise] };
let mockCanUpload = true;

jest.mock('react-router-dom', () => ({ useNavigate: () => mockNavigate }));
jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => ({
    com_skill_center_from_me: 'Fixture264693325825105',
    com_skill_center_from_platform: 'Fixture26469332582022519994',
    com_skill_center_upload: 'Upload skill',
    com_skill_center_manage: 'Manage skills',
  }[key] ?? key),
}));
jest.mock('~/hooks/useIsClipped', () => ({ useIsClipped: () => [() => undefined, true] }));
jest.mock('~/utils', () => ({ cn: (...values: unknown[]) => values.filter(Boolean).join(' ') }));
jest.mock('bisheng-icons', () => {
  const icons = new Proxy({}, { get: () => () => null });
  return { Outlined: icons, Filled: icons, Colored: icons };
});
jest.mock('../useSkillCenter', () => ({
  useSkillCenter: () => ({
    canUpload: mockCanUpload,
    personal: { data: mockRows.current.filter((skill) => skill.source === 'personal' && skill.enabled), isLoading: false, isError: false, refetch: jest.fn() },
    platform: { data: mockRows.current.filter((skill) => skill.source === 'platform' && skill.enabled), isLoading: false, isError: false, refetch: jest.fn() },
  }),
}));

function Menu({ selected = [] as TaskModeSkill[], onChange = jest.fn(), onUpload = jest.fn(), mobile = false }) {
  return (
    <DropdownMenu open>
      <DropdownMenuContent>
        <SkillMenuPanel selected={selected} onChange={onChange} onUpload={onUpload} onBack={mobile ? jest.fn() : undefined} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

beforeEach(() => {
  mockNavigate.mockReset();
  mockRows.current = [personal, enterprise];
  mockCanUpload = true;
});

it.each([false, true])('keeps skill selection and management without upload permission (mobile: %s)', mobile => {
  mockCanUpload = false;
  const onChange = jest.fn();
  render(<Menu mobile={mobile} onChange={onChange} />);
  expect(screen.queryByRole('menuitem', { name: 'Upload skill' })).not.toBeInTheDocument();
  expect(screen.getByRole('menuitem', { name: 'Manage skills' })).toBeVisible();
  fireEvent.click(screen.getByRole('menuitem', { name: /Enterprise/ }));
  expect(onChange).toHaveBeenCalledWith([expect.objectContaining({ id: enterprise.id })]);
});

it('opens upload from the mobile skill menu when allowed', () => {
  const onUpload = jest.fn();
  render(<Menu mobile onUpload={onUpload} />);
  fireEvent.click(screen.getByRole('menuitem', { name: 'Upload skill' }));
  expect(onUpload).toHaveBeenCalledTimes(1);
});

it('checks a row without closing the menu or opening the skill center', () => {
  const onChange = jest.fn();
  render(<Menu onChange={onChange} />);
  fireEvent.click(screen.getAllByRole('menuitem', { name: /Fixture2151221516/ })[0]);
  expect(onChange).toHaveBeenCalledWith([expect.objectContaining({ id: expect.any(Number), name: 'pdf' })]);
  expect(mockNavigate).not.toHaveBeenCalled();
  expect(screen.getAllByRole('menuitem', { name: /Fixture2151221516/ })).toHaveLength(2);
});

it('shows only the enabled personal skill when display names match across different IDs and names', () => {
  mockRows.current = [personal, { ...enterprise, displayName: personal.displayName }];
  render(<Menu />);
  expect(screen.getAllByRole('menuitem', { name: /Fixture2151221516/ })).toHaveLength(1);
  expect(screen.queryByText(/Fixture26469332582022519994/)).not.toBeInTheDocument();
});

it('keeps distinct display names even if the directories match', () => {
  mockRows.current = [personal, { ...enterprise, name: personal.name }];
  render(<Menu />);
  const items = screen.getAllByRole('menuitem', { name: /Fixture2151221516/ });
  expect(items).toHaveLength(2);
  expect(screen.getByText(/Fixture264693325825105/)).toBeVisible();
  expect(screen.getByText(/Fixture26469332582022519994/)).toBeVisible();
});

it('leaves only the enterprise row after the personal skill is turned off', () => {
  mockRows.current = [{ ...personal, enabled: false }, { ...enterprise, displayName: personal.displayName }];
  render(<Menu />);
  expect(screen.getAllByRole('menuitem', { name: /Fixture2151221516/ })).toHaveLength(1);
  expect(screen.getByText(/Fixture26469332582022519994/)).toBeVisible();
  expect(screen.queryByText(/Fixture264693325825105/)).not.toBeInTheDocument();
});

it('keeps the full text for a clipped row without opening details', () => {
  render(<Menu />);
  expect(screen.getByText(/Fixture2001020154299923034024456382713582826126/)).toBeInTheDocument();
  expect(mockNavigate).not.toHaveBeenCalled();
});

it('filters both sources by name, description and original localized copy', () => {
  mockRows.current = [
    { ...personal, displayName: 'CSV totals', description: 'Aggregate invoices' },
    { ...enterprise, displayName: 'Document writer', description: 'Create reports', searchText: 'Original template' },
    { ...personal, id: 11, displayName: 'Disabled CSV', enabled: false },
  ];
  render(<Menu />);
  const input = screen.getByRole('searchbox');
  for (const query of ['  cSv  ', 'INVOICES']) {
    fireEvent.change(input, { target: { value: query } });
    expect(screen.getByRole('menuitem', { name: /CSV totals/ })).toBeVisible();
    expect(screen.queryByRole('menuitem', { name: /Document writer/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Disabled CSV/ })).not.toBeInTheDocument();
  }
  fireEvent.change(input, { target: { value: 'original template' } });
  expect(screen.getByRole('menuitem', { name: /Document writer/ })).toBeVisible();
  expect(screen.queryByRole('menuitem', { name: /CSV totals/ })).not.toBeInTheDocument();
});

it('keeps keyboard typing and clearing in the open menu', async () => {
  const user = userEvent.setup();
  const onChange = jest.fn();
  render(<Menu onChange={onChange} />);
  const input = screen.getByRole('searchbox');
  await user.type(input, 'unmatched query');
  expect(input).toHaveValue('unmatched query');
  expect(input).toHaveFocus();
  expect(screen.getByRole('status')).toHaveTextContent('com_skill_center_no_results');
  expect(screen.getByRole('menuitem', { name: 'Upload skill' })).toBeVisible();
  expect(screen.getByRole('menuitem', { name: 'Manage skills' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'com_ui_clear' }));
  expect(input).toHaveValue('');
  expect(input).toHaveFocus();
  expect(screen.getAllByRole('menuitem', { name: /Fixture2151221516/ })).toHaveLength(2);
  expect(onChange).not.toHaveBeenCalled();
});

it('preserves selections outside the search results when selecting another skill', () => {
  const selected: TaskModeSkill[] = [{ id: personal.id, name: personal.name, display_name: personal.displayName, description: personal.description }];
  const onChange = jest.fn();
  render(<Menu selected={selected} onChange={onChange} />);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: enterprise.description } });
  fireEvent.click(screen.getByRole('menuitem', { name: /Fixture2151221516/ }));
  expect(onChange).toHaveBeenCalledWith([...selected, expect.objectContaining({ id: enterprise.id })]);
  expect(mockNavigate).not.toHaveBeenCalled();
});

it('keeps the catalog empty state when every skill is disabled', () => {
  mockRows.current = [{ ...personal, enabled: false }];
  render(<Menu />);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'pdf' } });
  expect(screen.getByRole('status')).toHaveTextContent('com_skill_center_empty');
});
