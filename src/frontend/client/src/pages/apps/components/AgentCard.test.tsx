import { fireEvent, render, screen } from '@testing-library/react';
import { AgentCard } from './AgentCard';

let mockMobile = false;
jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => key,
  useMediaQuery: (query: string) => mockMobile && query.includes('max-width'),
}));
jest.mock('~/utils', () => ({ cn: () => '' }));
jest.mock('~/mock/demo/DemoTag', () => ({ DemoTag: () => null }));
jest.mock('~/components/Avator', () => () => null);
jest.mock('../hooks/useLazyAppSharePermission', () => ({ useLazyAppSharePermission: () => ({}) }));

it.each([true, false])('keeps the offline badge and disables both card and launch action (mobile=%s)', mobile => {
  mockMobile = mobile;
  const start = jest.fn();
  const app = { id: 'a', name: 'Review', description: '', user_id: 'u', logo: '', flow_type: 35, slug: 'review' };
  const view = render(<AgentCard agent={{ ...app, app_state: 'stopped' }} onStartChat={start} />);
  expect(screen.getByText('com_app_state_stopped')).toBeInTheDocument();
  fireEvent.click(screen.getByTestId('app-card'));
  expect(screen.getByTestId('app-card-start')).toBeDisabled();
  fireEvent.click(screen.getByTestId('app-card-start'));
  expect(start).not.toHaveBeenCalled();
  view.rerender(<AgentCard agent={{ ...app, app_state: 'online' }} onStartChat={start} />);
  fireEvent.click(screen.getByTestId('app-card-start'));
  expect(start).toHaveBeenCalledTimes(1);
});
