import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { normalizeApiError } from '@bisheng/api-client';
import { AliveScope } from 'react-activation';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { getNavigation } from '~/api/navigation';
import MenuApprovalPluginGate from '../MenuApprovalPluginGate';
import { NavigationProvider } from './NavigationProvider';

jest.mock('~/api/approval', () => ({ checkMenuAccessPendingApi: jest.fn() }));
jest.mock('~/api/navigation', () => ({ getNavigation: jest.fn() }));
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { tenant_id: 9, id: '14' } }),
  useLocalize: () => (key: string) => key,
}));
let mockChannel = 'web';
jest.mock('~/hooks/useClientEnvironment', () => ({ useClientEnvironment: () => ({ channel: mockChannel }) }));
jest.mock('~/utils/clientEnvironment', () => ({ readDesktopPresentation: () => ({}) }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => null }));
jest.mock('./CustomizeSidebar', () => ({ CustomizeSidebar: () => null }));

const query = jest.mocked(getNavigation);
const snapshot = {
  tenant_id: 9, user_id: 14, revision: 'v1', web_menu: ['home', 'workstation'],
  menu_approval_mode_workbench: false, entries: [],
};
const offline = normalizeApiError({ code: 'ERR_NETWORK' }, { message: 'offline' });
function workspace() {
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/c/new']}>
    <NavigationProvider><AliveScope><Routes>
      <Route path="/c/new" element={<MenuApprovalPluginGate pluginId="home"><input aria-label="draft" /></MenuApprovalPluginGate>} />
      <Route path="*" element={<p>Denied</p>} />
    </Routes></AliveScope></NavigationProvider>
  </MemoryRouter></QueryClientProvider>);
  return () => act(async () => { await client.invalidateQueries(['enterprise-navigation']); });
}

it('retains the mounted draft on a transient background outage and checks access again before restoring it', async () => {
  query.mockResolvedValueOnce(snapshot).mockRejectedValueOnce(offline).mockResolvedValueOnce(snapshot)
    .mockRejectedValueOnce(offline).mockResolvedValueOnce({ ...snapshot, web_menu: ['workstation'] });
  const refresh = workspace();
  const draft = await screen.findByRole('textbox');
  fireEvent.change(draft, { target: { value: 'unsent' } });
  await refresh();
  await screen.findByRole('button', { name: 'com_ui_retry' });
  expect(draft).not.toBeVisible();
  expect(draft).toBeInTheDocument();
  fireEvent.click(screen.getByText('com_ui_retry'));
  expect(await screen.findByRole('textbox')).toHaveValue('unsent');
  await refresh();
  fireEvent.click(await screen.findByText('com_ui_retry'));
  expect(await screen.findByText('Denied')).toBeVisible();
  expect(screen.queryByDisplayValue('unsent')).toBeNull();
});

it('does not expose the workspace before its first response or retain it after denial', async () => {
  query.mockRejectedValueOnce(offline).mockResolvedValueOnce(snapshot)
    .mockRejectedValueOnce(normalizeApiError({ response: { status: 403 } }, { message: 'denied' }));
  const refresh = workspace();
  await screen.findByRole('alert');
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.click(screen.getByText('com_ui_retry'));
  const draft = await screen.findByRole('textbox');
  await refresh();
  await waitFor(() => expect(draft).not.toBeInTheDocument());
});

it('acknowledges desktop navigation retry without reloading an unsent draft', async () => {
  mockChannel = 'desktop';
  try {
    query.mockResolvedValueOnce(snapshot).mockRejectedValueOnce(offline).mockResolvedValueOnce(snapshot);
    const refresh = workspace();
    const draft = await screen.findByRole('textbox');
    fireEvent.change(draft, { target: { value: 'still editing' } });
    await refresh();
    await screen.findByRole('button', { name: 'com_ui_retry' });
    const retry = new CustomEvent('dsh:retry-sidebar', { cancelable: true });
    act(() => { window.dispatchEvent(retry); });
    expect(retry.defaultPrevented).toBe(true);
    expect(await screen.findByRole('textbox')).toBe(draft);
    expect(draft).toHaveValue('still editing');
  } finally {
    mockChannel = 'web';
  }
});
