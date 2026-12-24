import { render, screen } from '@testing-library/react';
import { StorageSection } from './StorageSection';

const mockRefresh = jest.fn();
const mockQuota = {
  status: 'normal', usedText: '2 GB', totalText: '5 GB', libraryUsedText: '1 GB', refresh: mockRefresh,
};

jest.mock('~/hooks/usePersonalStorageQuota', () => ({ usePersonalStorageQuota: () => mockQuota }));
jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string, opts?: Record<string, string>) =>
    opts ? Object.values(opts).join(' / ') : key,
}));

it('includes library bytes in the shared total without adding them twice', () => {
  render(<StorageSection />);
  expect(screen.getByText('2 GB / 5 GB')).toBeTruthy();
  expect(screen.getByText('1 GB')).toBeTruthy();
  expect(mockRefresh).toHaveBeenCalled();
});
