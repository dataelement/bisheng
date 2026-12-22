import { toast } from '@bisheng/ui';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import { skillApi } from '@/controllers/API/linsight';
import { showApiError } from '@/controllers/request';
import { SkillManagement } from './SkillManagement';

vi.mock('@/controllers/API/linsight', () => ({
  skillApi: { getSkillList: vi.fn(), setSkillRecommended: vi.fn(), setSkillUsageMode: vi.fn() },
}));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));
vi.mock('@/components/bs-comp/permission/PermissionDialog', () => ({ PermissionDialog: () => null }));
vi.mock('@/components/bs-comp/permission/useResourceActions', () => ({
  useResourceActions: () => ({ actions: {} }), hasResourceAction: () => false,
}));
vi.mock('./SkillDetailSheet', () => ({ SkillDetailSheet: () => null }));
vi.mock('./SkillFormDrawer', () => ({ SkillFormDrawer: () => null }));
vi.mock('./SkillUploadDialog', () => ({ SkillUploadDialog: () => null }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

async function renderRow(recommended: boolean, enabled = true) {
  vi.mocked(skillApi.getSkillList).mockResolvedValueOnce({
    total: 1, data: [{ id: 1, name: 'pdf', display_name: 'PDF', description: '', enabled,
      default_checked: true, usage_mode: 'default', recommended, source: 'manual' }],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SkillManagement />
    </QueryClientProvider>,
  );
  return screen.findAllByRole('switch');
}

const usageSelect = () => screen.getByRole('combobox', { name: 'capabilityUsage.ariaLabel' });
async function chooseUsage(name: RegExp) {
  fireEvent.click(usageSelect());
  fireEvent.click(await screen.findByRole('option', { name }));
}

it('keeps the next scope pending when an older skill list resolves', async () => {
  let stale!: () => void;
  let current!: () => void;
  vi.mocked(skillApi.getSkillList)
    .mockImplementationOnce(() => new Promise(resolve => { stale = () => resolve({ total: 0, data: [] }); }))
    .mockImplementationOnce(() => new Promise(resolve => { current = () => resolve({ total: 0, data: [] }); }));
  const client = new QueryClient();
  const page = (version: number) => (
    <QueryClientProvider client={client}><SkillManagement scopeVersion={version} /></QueryClientProvider>
  );
  const { container, rerender } = render(page(1));
  rerender(page(2));
  await act(async () => stale());
  expect(container.querySelector('tbody')).toHaveAttribute('aria-busy', 'true');
  await act(async () => current());
  expect(container.querySelector('tbody')).toHaveAttribute('aria-busy', 'false');
});

it('rolls back a failed recommendation', async () => {
  const error = new Error('save failed');
  vi.mocked(skillApi.setSkillRecommended).mockRejectedValueOnce(error);
  const [, recommend] = await renderRow(false);
  fireEvent.click(recommend);
  expect(skillApi.setSkillRecommended).toHaveBeenCalledWith('pdf', true);
  await waitFor(() => expect(showApiError).toHaveBeenCalledWith(error));
  expect(recommend.getAttribute('aria-checked')).toBe('false');
});

it('clears and disables the recommendation as soon as "always on" is chosen', async () => {
  const notice = vi.spyOn(toast, 'show').mockReturnValue('toast' as never);
  let resolve: (value: Awaited<ReturnType<typeof skillApi.setSkillUsageMode>>) => void = () => undefined;
  vi.mocked(skillApi.setSkillUsageMode).mockReturnValueOnce(new Promise((r) => { resolve = r; }));
  const [, recommend] = await renderRow(true);
  expect(screen.getAllByRole('switch')).toHaveLength(2);

  await chooseUsage(/capabilityUsage\.auto/);
  expect(skillApi.setSkillUsageMode).toHaveBeenCalledWith('pdf', 'auto');
  // Before the response: switched off, disabled, and the select is read-only while saving.
  expect(recommend.getAttribute('aria-checked')).toBe('false');
  expect(recommend.hasAttribute('disabled')).toBe(true);
  expect(usageSelect()).toHaveAttribute('aria-readonly', 'true');

  resolve({ ok: true, usage_mode: 'auto', default_checked: false, auto_enabled: true, recommendation_cleared: true });
  await waitFor(() => expect(notice).toHaveBeenCalledWith(expect.objectContaining({
    type: 'success', message: 'capabilityUsage.savedRecommendationCleared',
  })));
  expect(usageSelect()).toHaveTextContent('capabilityUsage.auto');
  expect(usageSelect()).not.toHaveAttribute('aria-readonly');
  expect(recommend.hasAttribute('disabled')).toBe(true);
});

it('restores usage and recommendation when the save fails', async () => {
  const error = new Error('save failed');
  vi.mocked(skillApi.setSkillUsageMode).mockRejectedValueOnce(error);
  const [, recommend] = await renderRow(true);

  await chooseUsage(/capabilityUsage\.auto/);

  await waitFor(() => expect(showApiError).toHaveBeenCalledWith(error));
  expect(usageSelect()).toHaveTextContent('capabilityUsage.default');
  expect(recommend.getAttribute('aria-checked')).toBe('true');
  expect(recommend.hasAttribute('disabled')).toBe(false);
});

it('confirms a plain usage change with the chosen mode', async () => {
  const notice = vi.spyOn(toast, 'show').mockReturnValue('toast' as never);
  vi.mocked(skillApi.setSkillUsageMode).mockResolvedValueOnce({
    ok: true, usage_mode: 'optional', default_checked: false, auto_enabled: false, recommendation_cleared: false,
  });
  await renderRow(false);
  await chooseUsage(/capabilityUsage\.optional/);
  await waitFor(() => expect(notice).toHaveBeenCalledWith(expect.objectContaining({ message: 'capabilityUsage.saved' })));
  expect(usageSelect()).toHaveTextContent('capabilityUsage.optional');
});

it('does not let a disabled skill change its usage', async () => {
  await renderRow(false, false);
  expect(usageSelect()).toHaveAttribute('aria-disabled', 'true');
  expect(usageSelect().closest('td')).toHaveAttribute('title', 'skillManage.autoEnabledNeedsEnable');
  fireEvent.click(usageSelect());
  expect(screen.queryByRole('option')).toBeNull();
  expect(skillApi.setSkillUsageMode).not.toHaveBeenCalled();
});
