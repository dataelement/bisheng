import { render, screen, fireEvent, act } from '@testing-library/react';
import { AppSearchBar } from './AppSearchBar';
jest.mock('~/hooks', () => ({ useMediaQuery: () => true, useLocalize: () => (key: string) => key }));
test('mobile square search debounces typing and clears immediately', () => {
  jest.useFakeTimers();
  const search = jest.fn();
  render(<AppSearchBar square query="" onSearch={search} />);
  const input = screen.getByRole('searchbox');
  fireEvent.change(input, { target: { value: 'abc' } });
  expect(search).not.toHaveBeenCalled();
  act(() => { jest.advanceTimersByTime(300); });
  expect(search).toHaveBeenCalledWith('abc');
  fireEvent.click(screen.getByLabelText('com_ui_clear'));
  expect(search).toHaveBeenLastCalledWith('');
  jest.useRealTimers();
});
