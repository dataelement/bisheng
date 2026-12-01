import { fireEvent, render, screen } from '@testing-library/react';
import { Link, MemoryRouter } from 'react-router-dom';
import { ProcurementCenterFolder } from './ProcurementCenterFolder';

let mockAllowed: boolean;

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/components/zhgyl/ProcurementCenterGate', () => ({
  useProcurementCenterAccess: () => ({ allowed: mockAllowed }),
}));
beforeEach(() => {
  mockAllowed = false;
});

function renderFolder(path = '/c/new') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ProcurementCenterFolder canOpenChatModules />
      <Link to="/square">发现广场</Link>
    </MemoryRouter>,
  );
}

test('an unauthorized account has no folder', () => {
  renderFolder('/c/new?module=order-tracking');
  expect(screen.queryByRole('button', { name: 'zhgyl.procurementCenter' })).toBeNull();
});

test('an authorized user can open the shared recommendation page from the folder', () => {
  mockAllowed = true;
  renderFolder();
  const folder = screen.getByRole('button', { name: 'zhgyl.procurementCenter' });
  expect(folder.getAttribute('aria-expanded')).toBe('false');
  fireEvent.click(folder);
  expect(folder.getAttribute('aria-expanded')).toBe('true');
  expect(screen.getByRole('link', { name: 'zhgyl.navigation' }).getAttribute('href'))
    .toBe('/procurement');
  expect(screen.getByRole('link', { name: 'zhgyl.forecast' })).toBeTruthy();
  expect(screen.getByRole('link', { name: 'zhgyl.orders' })).toBeTruthy();
  expect(screen.queryByRole('link', { name: /^zhgyl\.scenes\./ })).toBeNull();
});

test('the shared recommendation link stays selected inside an advisor chat', () => {
  mockAllowed = true;
  renderFolder('/app/app-transport/5?returnTo=%2Fprocurement');
  expect(screen.getByRole('link', { name: 'zhgyl.navigation' }).getAttribute('aria-current')).toBe('page');
});

test('a selected order page expands the folder and marks the current link', () => {
  mockAllowed = true;
  renderFolder('/c/new?module=order-tracking');
  expect(screen.getByRole('link', { name: 'zhgyl.orders' }).getAttribute('aria-current')).toBe('page');
});

test('leaving the procurement center clears the previous active row and collapses the folder', () => {
  mockAllowed = true;
  renderFolder();
  const folder = screen.getByRole('button', { name: 'zhgyl.procurementCenter' });
  fireEvent.click(folder);
  fireEvent.click(screen.getByRole('link', { name: 'zhgyl.navigation' }));
  expect(folder.getAttribute('aria-expanded')).toBe('true');
  expect(screen.getByRole('link', { name: 'zhgyl.navigation' }).getAttribute('aria-current')).toBe('page');

  fireEvent.click(screen.getByRole('link', { name: '发现广场' }));
  expect(folder.getAttribute('aria-expanded')).toBe('false');
  expect(screen.queryByRole('link', { name: 'zhgyl.navigation' })).toBeNull();

  fireEvent.click(folder);
  expect(screen.getByRole('link', { name: 'zhgyl.navigation' }).getAttribute('aria-current')).toBeNull();
});
