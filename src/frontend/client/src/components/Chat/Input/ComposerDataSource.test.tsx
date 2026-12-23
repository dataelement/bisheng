import { act, render, renderHook, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useConversationDataSource } from '~/hooks/useConversationDataSource';
import { getSelectableDataSources } from '~/api/dataSource';
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '~/components/ui';
import { ComposerDataSource } from './ComposerDataSource';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/api/dataSource', () => ({ getSelectableDataSources: jest.fn() }));
const sources = getSelectableDataSources as jest.Mock;

beforeEach(() => localStorage.clear());

function open(onChange = jest.fn()) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DropdownMenu open>
        <DropdownMenuTrigger>menu</DropdownMenuTrigger>
        <DropdownMenuContent><ComposerDataSource value={null} onChange={onChange} /></DropdownMenuContent>
      </DropdownMenu>
    </QueryClientProvider>,
  );
  return onChange;
}

it('shows no entry to a person without a usable data source', async () => {
  sources.mockResolvedValue([]);
  open();
  await act(async () => {});
  expect(sources).toHaveBeenCalled();
  expect(screen.queryByText('dshChat.dataSource')).toBeNull();
});

it('offers the usable data sources', async () => {
  sources.mockResolvedValue([{ id: 's1', name: 'Sales', description: 'Orders' }]);
  open();
  expect(await screen.findByText('dshChat.dataSource')).toBeTruthy();
});

it('keeps one selection per conversation and moves it when a new chat gets its id', () => {
  const { result, rerender } = renderHook(({ id }) => useConversationDataSource('u1', id), { initialProps: { id: 'new' } });
  const source = { id: 's1', name: 'Sales' };
  act(() => result.current.setSelected(source));
  act(() => result.current.promote('new', 'c1', source));
  expect(result.current.selected).toBeNull();
  rerender({ id: 'c1' });
  expect(result.current.selected).toEqual(source);
  const other = renderHook(() => useConversationDataSource('u2', 'c1'));
  expect(other.result.current.selected).toBeNull();
  const reopened = renderHook(() => useConversationDataSource('u1', 'c1'));
  expect(reopened.result.current.selected).toEqual(source);
  act(() => reopened.result.current.setSelected(null));
  expect(renderHook(() => useConversationDataSource('u1', 'c1')).result.current.selected).toBeNull();
});
