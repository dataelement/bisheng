import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useConversationDataSource } from '~/hooks/useConversationDataSource';
import { getSelectableDataSources } from '~/api/dataSource';
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '~/components/ui';
import { ChatResourceMenu } from './ChatResourceMenu';
import { ComposerDataSource } from './ComposerDataSource';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/api/dataSource', () => ({ getSelectableDataSources: jest.fn() }));
jest.mock('./AgentToolSelector', () => ({ useAgentToolSelection: () => ({}) }));
jest.mock('./ComposerToolPicker', () => ({ ComposerToolPicker: () => null }));
jest.mock('./KnowledgeSpaceDialog', () => ({ KnowledgeSpaceDialog: () => null }));
const sources = getSelectableDataSources as jest.Mock;

beforeEach(() => {
  localStorage.clear();
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});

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

function chip() {
  const onDataSourceChange = jest.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ChatResourceMenu value={[]} onChange={jest.fn()} dataSource={{ id: 's1', name: 'Sales' }} onDataSourceChange={onDataSourceChange} />
    </QueryClientProvider>,
  );
  return onDataSourceChange;
}

it('changes the data source from its name and removes it only from the cross', async () => {
  sources.mockResolvedValue([{ id: 's1', name: 'Sales', description: '' }, { id: 's2', name: 'Finance', description: '' }]);
  const onChange = chip();
  fireEvent.click(screen.getByTestId('chat-data-source-active'));
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Finance' }));
  expect(onChange).toHaveBeenCalledWith({ id: 's2', name: 'Finance' });
  fireEvent.click(screen.getByTestId('chat-data-source-remove'));
  expect(onChange).toHaveBeenLastCalledWith(null);
});

it('says so when no data source is left to change to', async () => {
  sources.mockResolvedValue([]);
  chip();
  fireEvent.click(screen.getByTestId('chat-data-source-active'));
  expect(await screen.findByText('com_list_no_results')).toBeTruthy();
});
