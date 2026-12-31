import { render, screen } from '@testing-library/react';
import { RequireLogin } from './RequireLogin';
import { redirectToLogin } from '~/utils/loginRedirect';

const mockState = { isAuthenticated: false, isUserLoading: true, user: null as unknown };
jest.mock('~/hooks', () => ({ useAuthContext: () => mockState }));
jest.mock('~/components/Auth', () => ({ LoginHandoff: ({ state }: { state: string }) => <span>{state}</span> }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => null }));
jest.mock('~/utils/loginRedirect', () => ({
  buildReturnTo: () => '/workspace/navigation/hosted/42?view=orders#today',
  redirectToLogin: jest.fn(),
}));

it('preserves the hosted deep link before the anonymous layout can log out, and stops loops', () => {
  const view = (enabled: boolean) => <RequireLogin enabled={enabled}><div>workspace</div></RequireLogin>;
  const { rerender, unmount } = render(view(false));
  expect(screen.getByText('workspace')).toBeInTheDocument();
  rerender(view(true));
  expect(screen.queryByText('workspace')).toBeNull();
  expect(redirectToLogin).not.toHaveBeenCalled();
  mockState.isUserLoading = false;
  rerender(view(true));
  expect(redirectToLogin).toHaveBeenCalledWith('/workspace/navigation/hosted/42?view=orders#today');
  unmount();
  const second = render(view(true));
  expect(screen.getByText('blocked')).toBeInTheDocument();
  expect(redirectToLogin).toHaveBeenCalledTimes(1);
  mockState.user = { id: 5 };
  second.rerender(view(true));
  const workspace = screen.getByText('workspace');
  second.rerender(view(false));
  expect(screen.getByText('workspace')).toBe(workspace);
});
