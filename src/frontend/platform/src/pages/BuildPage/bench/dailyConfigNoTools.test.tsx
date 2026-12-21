import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import { DailyChatConfig } from './DailyChatConfig';

const mocks = vi.hoisted(() => ({
  getDaily: vi.fn(), saveDaily: vi.fn(), getLinsight: vi.fn(), saveLinsight: vi.fn(), getTools: vi.fn(),
  t: (key: string) => key,
}));
vi.mock('@/controllers/API', () => ({
  getDailyConfigApi: mocks.getDaily,
  setDailyConfigApi: mocks.saveDaily,
  getLinsiConfigApi: mocks.getLinsight,
  setLinsiConfigApi: mocks.saveLinsight,
}));
vi.mock('@/controllers/API/tools', () => ({ getToolsApi: mocks.getTools }));
// A stable `t`: the config loader re-runs whenever `t` changes identity.
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('i18next', () => ({ default: { loadLanguages: async () => undefined, getFixedT: () => (key: string) => key } }));
vi.mock('@/controllers/request', () => ({ handleUiRequest: (handler: () => unknown) => handler, showApiError: vi.fn() }));
vi.mock('@/contexts/locationContext', async () => {
  const { createContext } = await import('react');
  return { locationContext: createContext({ reloadConfig: vi.fn(), appConfig: {} }) };
});
vi.mock('@/contexts/userContext', async () => {
  const { createContext } = await import('react');
  return { userContext: createContext({ user: { user_id: 1, role: 'admin' } }) };
});
vi.mock('./ConfigInheritanceBanner', () => ({
  default: () => null,
  resolveConfigEnvelope: (data: unknown) => ({ data, meta: { inherited_from_root: false, has_override: true } }),
}));
vi.mock('./IconUploadSection', () => ({ IconUploadSection: () => null }));
vi.mock('./OrgKbConfig', () => ({ default: () => null }));
vi.mock('./Preview', () => ({ default: () => null }));
vi.mock('./RecommendedAppsConfig', () => ({ default: () => null }));
vi.mock('./WelcomeExamplesConfig', () => ({ WelcomeExamplesConfig: () => null }));
vi.mock('./WorkbenchSensitivePolicy', () => ({ WorkbenchSensitivePolicy: () => null }));
vi.mock('./ToggleSection', () => ({ ToggleSection: ({ children }: { children: ReactNode }) => <div>{children}</div> }));

const STORED_EXAMPLES = { enabled: false, items: [{ id: 'a', title: 'Case', prompt: 'Do it', deepResearch: false }] };
const STORED_TOOLS = [{ id: 1, name: 'Web search', default_checked: true, children: [] }];

beforeEach(() => {
  vi.clearAllMocks();
  mocks.getDaily.mockResolvedValue({ welcomeMessage: 'Hi', tools: STORED_TOOLS, welcomeExamples: STORED_EXAMPLES });
  mocks.getLinsight.mockResolvedValue({ tools: [{ id: 9 }] });
  mocks.saveDaily.mockResolvedValue(true);
  mocks.saveLinsight.mockResolvedValue(true);
});

it('neither shows nor saves the available-tools list', async () => {
  render(<MemoryRouter><DailyChatConfig /></MemoryRouter>);
  await waitFor(() => expect(mocks.getDaily).toHaveBeenCalled());
  expect(screen.queryByText('bench.availableTools')).toBeNull();
  expect(screen.queryByText('toolSelector.selectedTools')).toBeNull();
  expect(mocks.getTools).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'save' }));

  await waitFor(() => expect(mocks.saveDaily).toHaveBeenCalledTimes(1));
  expect(mocks.saveDaily.mock.calls[0][0]).not.toHaveProperty('tools');
  expect(mocks.saveDaily.mock.calls[0][0].welcomeExamples).toEqual(STORED_EXAMPLES);
  // The task-mode config still round-trips its stored tools untouched.
  expect(mocks.saveLinsight).toHaveBeenCalledWith(expect.objectContaining({ tools: [{ id: 9 }] }));
});
