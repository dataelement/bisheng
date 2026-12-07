import { fireEvent, render, screen, within } from '@testing-library/react';
import { Content, Root, Trigger } from '@radix-ui/react-dropdown-menu';
import { useState } from 'react';
import { KnowledgeSpaceDialog } from './KnowledgeSpaceDialog';
import type { KnowledgeItem } from './knowledgeTypes';

const spaces = [
  { id: '1', name: 'Policy' },
  { id: '2', name: 'Product', description: '  Product specifications and release notes  ' },
  { id: '41', name: 'Empty', description: ' \n ' },
  { id: '42', name: 'Unconfigured', description: null },
];
let mockError = false;
const mockRetry = jest.fn();
jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => key,
}));
let mockHasMore = false;
const mockLoadMore = jest.fn();
jest.mock('~/hooks/useVisibleKnowledgeSpaces', () => ({
  useVisibleKnowledgeSpaces: ({ keyword }) => ({
    spaces: spaces.filter((item) => item.name.toLowerCase().includes(keyword.toLowerCase())),
    isFetching: false, isError: mockError, retry: mockRetry,
    hasMore: mockHasMore, loadMore: mockLoadMore,
  }),
}));

function renderPicker(initialValue: KnowledgeItem[], onChange = jest.fn()) {
  function ControlledPicker() {
    const [value, setValue] = useState(initialValue);
    return <KnowledgeSpaceDialog value={value} onChange={(next) => {
      setValue(next);
      onChange(next);
    }} />;
  }
  render(
    <Root defaultOpen modal={false}>
      <Trigger>Resources</Trigger>
      <Content><ControlledPicker /></Content>
    </Root>,
  );
  return onChange;
}

const original = [{ id: 'org', name: 'Enterprise', type: 'org' as const }, { id: '1', name: 'Policy', type: 'space' as const }];
beforeEach(() => { mockError = false; mockHasMore = false; mockRetry.mockClear(); mockLoadMore.mockClear(); });

test('shows configured descriptions alongside names and omits blank descriptions', () => {
  renderPicker([]);
  const product = screen.getByRole('menuitemcheckbox', { name: 'Product' });
  const name = within(product).getByText('Product');
  const description = within(product).getByText('Product specifications and release notes');
  expect(name.nextElementSibling).toBe(description);
  expect(product).toHaveAttribute('aria-description', 'Product specifications and release notes');
  for (const spaceName of ['Policy', 'Empty', 'Unconfigured']) {
    const row = screen.getByRole('menuitemcheckbox', { name: spaceName });
    expect(within(row).getByText(spaceName).nextElementSibling).toBeNull();
    expect(row).not.toHaveAttribute('aria-description');
  }
});

test('checking and unchecking a row updates the controlled selection without closing', () => {
  const onChange = renderPicker([original[0]]);
  const product = screen.getByRole('menuitemcheckbox', { name: 'Product' });
  expect(product).not.toBeChecked();
  fireEvent.click(product);
  expect(product).toBeChecked();
  expect(onChange).toHaveBeenNthCalledWith(1, [original[0], { id: '2', name: 'Product', type: 'space' }]);
  expect(screen.getByRole('menu')).toContainElement(product);

  fireEvent.click(product);
  expect(product).not.toBeChecked();
  expect(onChange).toHaveBeenNthCalledWith(2, [original[0]]);
  expect(screen.getByRole('menu')).toContainElement(product);
});

test('search preserves the applied selection and organization knowledge', () => {
  const onChange = renderPicker(original);
  const added = { id: '2', name: 'Product', type: 'space' };
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Product' }));
  expect(onChange).toHaveBeenNthCalledWith(1, [...original, added]);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Policy' } });
  expect(screen.queryByRole('menuitemcheckbox', { name: 'Product' })).toBeNull();
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Policy' }));
  expect(onChange).toHaveBeenNthCalledWith(2, [original[0], added]);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '' } });
  expect(screen.getByRole('menuitemcheckbox', { name: 'Product' })).toBeChecked();
  expect(screen.getByRole('menuitemcheckbox', { name: 'Policy' })).not.toBeChecked();
});

test('catalog failures offer retry without changing the selection', () => {
  mockError = true;
  const onChange = renderPicker(original);
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.queryByRole('menuitemcheckbox')).toBeNull();
  fireEvent.click(screen.getByText('dshChat.retryKnowledge'));
  expect(mockRetry).toHaveBeenCalledTimes(1);
  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByRole('menu')).toBeInTheDocument();
});

test('selection limit blocks adding a new space but permits removing a selected one', () => {
  const other = Array.from({ length: 49 }, (_, index) => ({ id: String(index + 3), name: String(index), type: 'space' as const }));
  const onChange = renderPicker([original[1], ...other]);
  const product = screen.getByRole('menuitemcheckbox', { name: 'Product' });
  expect(product).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Policy' }));
  expect(onChange).toHaveBeenNthCalledWith(1, other);
  expect(product).not.toHaveAttribute('aria-disabled');
  fireEvent.click(product);
  expect(product).toBeChecked();
  expect(onChange).toHaveBeenNthCalledWith(2, [...other, { id: '2', name: 'Product', type: 'space' }]);
});

test('blank candidate page continues and preserves a saved selection absent from that page', () => {
  mockHasMore = true;
  const saved = { id: '999', name: 'Saved direct grant', type: 'space' as const };
  const onChange = renderPicker([saved]);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'no match yet' } });
  fireEvent.click(screen.getByText('dshChat.loadMoreKnowledge'));
  expect(mockLoadMore).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('dshChat.noKnowledgeMatch')).not.toBeInTheDocument();
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '' } });
  fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'Product' }));
  expect(onChange).toHaveBeenCalledWith([saved, { id: '2', name: 'Product', type: 'space' }]);
});
