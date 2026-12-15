import { notification } from '@bisheng/ui';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { skillApi } from '@/controllers/API/linsight';
import { showApiError } from '@/controllers/request';
import { SkillManagement } from './SkillManagement';

vi.mock('@/controllers/API/linsight', () => ({
  skillApi: { getSkillList: vi.fn(), setSkillRecommended: vi.fn(), setSkillAutoEnabled: vi.fn() },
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

async function renderRow(recommended: boolean) {
  vi.mocked(skillApi.getSkillList).mockResolvedValueOnce({
    total: 1, data: [{ id: 1, name: 'pdf', display_name: 'PDF', description: '', enabled: true,
      default_checked: false, recommended, source: 'manual' }],
  });
  render(<SkillManagement />);
  return screen.findAllByRole('switch');
}

it('rolls back a failed recommendation', async () => {
  const error = new Error('save failed');
  vi.mocked(skillApi.setSkillRecommended).mockRejectedValueOnce(error);
  const [, recommend] = await renderRow(false);
  fireEvent.click(recommend);
  expect(skillApi.setSkillRecommended).toHaveBeenCalledWith('pdf', true);
  await waitFor(() => expect(showApiError).toHaveBeenCalledWith(error));
  expect(recommend.getAttribute('aria-checked')).toBe('false');
});

it('clears the recommendation and disables the switch after automatic activation', async () => {
  const notice = vi.spyOn(notification, 'open').mockReturnValue('notice');
  vi.mocked(skillApi.setSkillAutoEnabled).mockResolvedValueOnce({ recommendation_cleared: true });
  const [, recommend, automatic] = await renderRow(true);
  fireEvent.click(automatic);
  await waitFor(() => expect(notice).toHaveBeenCalled());
  expect(recommend.getAttribute('aria-checked')).toBe('false');
  expect(recommend.hasAttribute('disabled')).toBe(true);
});
