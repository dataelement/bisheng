import { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { SelectableSkill } from '~/api/linsight';
import type { TaskModeSkill } from '~/store/linsight';
import { RecommendedSkills } from './RecommendedSkills';
import { SELECTABLE_SKILLS_KEY } from './Input/useSkillPreferences';

beforeAll(() => {
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});

const mockSetAvailability = jest.fn();
const mockToast = jest.fn();
jest.mock('~/api/skillCenter', () => ({ setSkillAvailability: (...args: unknown[]) => mockSetAvailability(...args) }));
jest.mock('~/api/linsight', () => ({ getSelectableSkills: jest.fn() }));
jest.mock('~/hooks', () => ({ useAuthContext: () => ({ user: { id: 'u1' } }) }));
jest.mock('~/hooks/useLocalize', () => () => (key: string, options?: Record<string, string>) => (options ? `${key}:${options[0]}` : key));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockToast }) }));

const closed: SelectableSkill = { id: 7, name: 'pdf', display_name: 'Read PDF', description: '', recommended: true, enabled: false };

let latest: TaskModeSkill[] = [];
function Row({ rows }: { rows: SelectableSkill[] }) {
  const [selected, setSelected] = useState<TaskModeSkill[]>([]);
  latest = selected;
  return <RecommendedSkills skills={rows} selected={selected} disabled={false} onChange={setSelected} />;
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(SELECTABLE_SKILLS_KEY, [closed]);
  const invalidate = jest.spyOn(client, 'invalidateQueries');
  render(<QueryClientProvider client={client}><Row rows={[closed]} /></QueryClientProvider>);
  return { client, invalidate };
}
const cached = (client: QueryClient) => client.getQueryData<SelectableSkill[]>(SELECTABLE_SKILLS_KEY)?.[0].enabled;

beforeEach(() => { mockSetAvailability.mockReset(); mockToast.mockReset(); latest = []; });

test('clicking a recommended skill that is off turns it on and selects it (AC-33)', async () => {
  mockSetAvailability.mockResolvedValue(undefined);
  const { client, invalidate } = mount();
  fireEvent.click(screen.getByRole('button', { name: 'Read PDF' }));
  await waitFor(() => expect(mockSetAvailability).toHaveBeenCalledWith(7, true));
  expect(cached(client)).toBe(true);
  expect(latest.map((skill) => skill.name)).toEqual(['pdf']);
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith({ message: 'com_skill_recommended_enabled:Read PDF', severity: 'success' }));
  expect(invalidate).toHaveBeenCalledWith(SELECTABLE_SKILLS_KEY);
  expect(invalidate).toHaveBeenCalledWith(['skill-center']);
  expect(invalidate).toHaveBeenCalledWith(['capability-center']);
});

test('a failed turn-on rolls back the cache and the selection', async () => {
  mockSetAvailability.mockRejectedValue(new Error('denied'));
  const { client } = mount();
  fireEvent.click(screen.getByRole('button', { name: 'Read PDF' }));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith({ message: 'com_skill_recommended_enable_failed', severity: 'error' }));
  expect(cached(client)).toBe(false);
  expect(latest).toEqual([]);
});
