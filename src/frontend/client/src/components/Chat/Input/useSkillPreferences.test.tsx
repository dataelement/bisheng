import { useState } from 'react';
import { act, render, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { SelectableSkill } from '~/api/linsight';
import type { TaskModeSkill } from '~/store/linsight';
import { SELECTABLE_SKILLS_KEY, useSkillPreferences } from './useSkillPreferences';

let mockRows: SelectableSkill[] = [];
jest.mock('~/api/linsight', () => ({
  getSelectableSkills: async () => mockRows,
  pickerSkills: jest.requireActual('~/api/linsight').pickerSkills,
}));
jest.mock('~/hooks', () => ({ useAuthContext: () => ({ user: { id: 'u1' } }) }));

const brief = { id: 1, name: 'brief', display_name: 'Brief', description: '' };
const report = { id: 2, name: 'report', display_name: 'Report', description: '' };
const hidden = { id: 3, name: 'hidden', display_name: 'Hidden', description: '', recommended: true, enabled: false };

let latest: TaskModeSkill[] = [];
let choose: (items: TaskModeSkill[]) => void;
function Owner() {
  const state = useState<TaskModeSkill[]>([]);
  latest = state[0];
  choose = state[1];
  useSkillPreferences(true, state);
  return null;
}

function mount(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return { client, view: render(<QueryClientProvider client={client}><Owner /></QueryClientProvider>) };
}
const names = () => latest.map((skill) => skill.name);
const stored = () => JSON.parse(localStorage.getItem('bs:u1:selectedSkills') ?? 'null');

beforeEach(() => { localStorage.clear(); latest = []; });

test('preselects a default once and restores the selection after a reload (AC-29)', async () => {
  mockRows = [{ ...brief, default_checked: true }, report, hidden];
  const first = mount();
  await waitFor(() => expect(names()).toEqual(['brief']));
  await waitFor(() => expect(stored()).toEqual(['brief']));
  first.view.unmount();
  localStorage.setItem('bs:u1:selectedSkills', JSON.stringify(['report']));
  mount();
  await waitFor(() => expect(names()).toEqual(['report']));
});

test('drops a skill that is no longer turned on and never selects a recommendation-only row (AC-28, AC-30)', async () => {
  localStorage.setItem('bs:u1:selectedSkills', JSON.stringify(['brief', 'hidden']));
  localStorage.setItem('bs:u1:skillDefaultsApplied', '[]');
  mockRows = [brief, hidden];
  const { client } = mount();
  await waitFor(() => expect(names()).toEqual(['brief']));
  client.setQueryData(SELECTABLE_SKILLS_KEY, [report]);
  await waitFor(() => expect(names()).toEqual([]));
  await waitFor(() => expect(stored()).toEqual([]));
});

test('a skill that becomes a default mid-session is preselected on the next catalog change (AC-24)', async () => {
  localStorage.setItem('bs:u1:skillDefaultsApplied', '[]');
  mockRows = [brief, report];
  const { client } = mount();
  await waitFor(() => expect(stored()).toEqual([]));
  client.setQueryData(SELECTABLE_SKILLS_KEY, [brief, { ...report, default_checked: true }]);
  await waitFor(() => expect(names()).toEqual(['report']));
});

test('restores the selected ID when different display names share a directory', async () => {
  const other = { ...brief, id: 9, display_name: 'Other brief', default_checked: true };
  mockRows = [brief, other];
  const first = mount();
  await waitFor(() => expect(latest[0]?.id).toBe(9));
  act(() => choose([brief]));
  await waitFor(() => expect(stored()).toEqual(['brief:1']));
  first.view.unmount();
  mount();
  await waitFor(() => expect(latest).toMatchObject([{ id: 1, display_name: 'Brief' }]));
});
