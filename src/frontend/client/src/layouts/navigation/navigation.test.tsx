import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { CustomizeSidebar } from './CustomizeSidebar';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { useSquareTypes } from '~/pages/square/useSquareTypes';
import { useSidebarEntries, splitSidebarEntries } from '../WorkbenchSidebar/useSidebarEntries';
import MenuApprovalPluginGate from '../MenuApprovalPluginGate';
import { NavigationContext, canApply } from './context';
import { HostedWorkspace } from './HostedWorkspace';
import type { Navigation } from './layout';

jest.mock('~/api/request', () => ({ platformAuth: {} }));
jest.mock('~/hooks/useClientEnvironment', () => ({ useClientEnvironment: () => ({ channel: 'web' }) }));
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: { plugins: ['workstation', 'home', 'apps'] } }),
  useLocalize: () => (key: string) => key,
  useWorkbenchMenuNames: () => ({ knowledge: 'Knowledge', apps: 'Apps', channel: 'Subscription', home: 'Home' }),
}));
jest.mock('bisheng-icons', () => {
  const icons = new Proxy({}, { get: () => () => null });
  return { Outlined: icons, Filled: icons };
});

const layout: Navigation = {
  user_id: 12, tenant_id: 4, revision: 'one',
  menu_approval_mode_workbench: true,
  web_menu: ['workstation', 'square', 'capabilities'],
  entries: [
    { id: 'square', kind: 'builtin', access: 'granted', group: 'sidebar', label: 'Explore', icon: '' },
    { id: '123', kind: 'hosted', access: 'granted', group: 'sidebar', label: 'Orders', icon: '', slug: 'orders' },
    { id: '456', kind: 'external', access: 'granted', group: 'sidebar', label: 'Supplier', icon: '' },
    { id: 'capabilities', kind: 'builtin', access: 'granted', group: 'sidebar', label: 'Manage', icon: '' },
    { id: 'subscription', kind: 'builtin', access: 'apply', group: 'more', label: '', icon: '' },
  ],
};
const state = { layout, changes: [], save: jest.fn(), retryLayout: jest.fn() };
function Entries() {
  const { shown, more } = splitSidebarEntries(useSidebarEntries(), true);
  const types = useSquareTypes();
  return <>
    <output data-testid="sidebar">{shown.map(entry => entry.label).join(',')}</output>
    <output data-testid="more">{more.map(entry => entry.to).join(',')}</output>
    <output data-testid="square">{types.map(tab => tab.type).join(',')}</output>
  </>;
}
function Address() {
  const { pathname, search } = useLocation();
  return <output>{pathname + search}</output>;
}

it('respects explicit groups even beyond the old cap, skills do not require home and single apps grant no categories', () => {
  render(<MemoryRouter><NavigationContext.Provider value={state}><Entries /></NavigationContext.Provider></MemoryRouter>);
  expect(screen.getByTestId('sidebar')).toHaveTextContent('Explore,Orders,Supplier,Manage');
  expect(screen.getByTestId('more')).toHaveTextContent('/menu-unavailable?plugin=subscription');
  expect(screen.getByTestId('square')).toHaveTextContent(/^skills$/);
  expect(canApply(layout, 'apps')).toBe(false);
  expect(canApply(layout, 'subscription')).toBe(true);
  expect(canApply(layout, 'home')).toBe(true);
});

it('drops an already open module after revocation even when approvals are disabled', () => {
  const view = (snapshot: Navigation) => <MemoryRouter initialEntries={['/square']}>
    <NavigationContext.Provider value={{ ...state, layout: snapshot }}>
      <Routes>
        <Route path="/square" element={<MenuApprovalPluginGate pluginId="square">Active</MenuApprovalPluginGate>} />
        <Route path="*" element={<Address />} />
      </Routes>
    </NavigationContext.Provider>
  </MemoryRouter>;
  const { rerender } = render(view(layout));
  expect(screen.getByText('Active')).toBeInTheDocument();
  rerender(view({ ...layout, web_menu: ['workstation'], entries: [], menu_approval_mode_workbench: false }));
  expect(screen.getByText('/menu-unavailable')).toBeInTheDocument();
  expect(screen.queryByText('Active')).not.toBeInTheDocument();
});

it('opens a granted hosted app without apps permission and rejects a non-slug or missing app', () => {
  const view = (snapshot: Navigation, suspended = false) => <MemoryRouter initialEntries={['/navigation/hosted/123']}>
    <NavigationContext.Provider value={{ ...state, layout: snapshot, suspended }}>
      <Routes>
        <Route path="/navigation/hosted/:id" element={<HostedWorkspace />} />
        <Route path="*" element={<Address />} />
      </Routes>
    </NavigationContext.Provider>
  </MemoryRouter>;
  const { rerender } = render(view(layout));
  expect(screen.getByTitle('Orders')).toHaveAttribute('src', '/apps/orders/');
  expect(screen.getByTitle('Orders')).toHaveAttribute('sandbox', 'allow-scripts allow-forms');
  const fallback = screen.getByRole('link', {name:'com_linsight_opens_in_new_tab'});
  expect(fallback).toHaveAttribute('href', '/apps/orders/');
  expect(fallback).toHaveAttribute('rel', 'noopener noreferrer');
  const frame = screen.getByTitle('Orders');
  rerender(view(layout, true));
  rerender(view(layout));
  expect(screen.getByTitle('Orders')).toBe(frame);
  rerender(view({ ...layout, entries: [{ ...layout.entries[1], slug: '../other' }] }));
  expect(screen.queryByTitle('Orders')).not.toBeInTheDocument();
  expect(screen.getByText('/menu-unavailable')).toBeInTheDocument();
});

it('keeps editing in the sidebar, retries a failed cross-group move and confirms reset', async () => {
  const save = jest.fn().mockRejectedValueOnce(new Error('Storage full')).mockResolvedValue(undefined);
  const close = jest.fn();
  const anchor = { current: document.createElement('nav') };
  const original = window.ResizeObserver;
  window.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  try {
    render(<MemoryRouter><NavigationContext.Provider value={{ ...state, save }}>
      <CustomizeSidebar anchor={anchor} readFailed={false} onClose={close} onRetry={jest.fn()} />
    </NavigationContext.Provider></MemoryRouter>);
    const editor = within(screen.getByTestId('sidebar-editor'));
    expect(editor.getByRole('separator')).toHaveAccessibleName('com_workbench_sidebar.more');
    expect(editor.queryByRole('checkbox')).toBeNull();
    fireEvent.keyDown(editor.getByText('Manage'), { key: 'ArrowDown' });
    await editor.findByRole('alert');
    expect(save).toHaveBeenCalledWith([expect.objectContaining({ key: 'builtin:capabilities', group: 'more', index: 0 })]);
    fireEvent.click(editor.getByText('com_ui_retry'));
    await waitFor(() => expect(editor.queryByRole('alert')).toBeNull());
    expect(save).toHaveBeenCalledTimes(2);
    fireEvent.click(editor.getByText('com_workbench_sidebar.reset'));
    expect(editor.getByText('com_workbench_sidebar.resetTitle')).toBeVisible();
    expect(editor.getByText('com_workbench_sidebar.resetConfirm')).toBeVisible();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(close).not.toHaveBeenCalled();
    expect(save).toHaveBeenCalledTimes(2);
    fireEvent.click(editor.getByText('com_workbench_sidebar.reset'));
    fireEvent.click(editor.getByText('com_workbench_sidebar.resetAction'));
    await waitFor(() => expect(editor.queryByText('com_workbench_sidebar.resetAction')).toBeNull());
    expect(save).toHaveBeenLastCalledWith([]);
    fireEvent.click(editor.getByText('com_workbench_sidebar.done'));
    expect(close).toHaveBeenCalledTimes(1);
  } finally {
    window.ResizeObserver = original;
  }
});
