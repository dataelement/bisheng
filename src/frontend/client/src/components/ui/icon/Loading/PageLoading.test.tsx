import { render, screen } from '@testing-library/react';
import { PageLoading, PageLoadingBoundary } from './PageLoading';
import { StartupLoading } from './StartupLoading';

jest.mock('./index', () => ({ LoadingIcon: () => <svg data-testid="page-icon" /> }));

it('continues startup through route, channel and articles and releases on the first ready commit', async () => {
  const layer = document.createElement('div');
  layer.id = 'brand-startup-layer';
  document.body.appendChild(layer);
  try {
    const { rerender } = render(<StartupLoading />);
    for (const stage of ['route', 'channel', 'articles']) {
      rerender(<PageLoadingBoundary><PageLoading key={stage} /></PageLoadingBoundary>);
      await Promise.resolve();
      expect(layer).toHaveAttribute('data-active');
      expect(screen.queryByTestId('page-icon')).toBeNull();
    }
    rerender(<PageLoadingBoundary>Ready</PageLoadingBoundary>);
    await Promise.resolve();
    expect(layer).not.toHaveAttribute('data-active');
    expect(screen.getByText('Ready')).toBeVisible();
    rerender(<PageLoadingBoundary><PageLoading /></PageLoadingBoundary>);
    expect(screen.getByTestId('page-icon')).toBeVisible();
    expect(layer).not.toHaveAttribute('data-active');
  } finally {
    layer.remove();
  }
});

it('keeps one mounted page icon across handoffs and simultaneous requests', () => {
  const { rerender } = render(<PageLoadingBoundary><PageLoading key="route" /></PageLoadingBoundary>);
  const icon = screen.getByTestId('page-icon');
  rerender(<PageLoadingBoundary><PageLoading key="channel" /><PageLoading key="articles" /></PageLoadingBoundary>);
  expect(screen.getByTestId('page-icon')).toBe(icon);
  rerender(<PageLoadingBoundary><PageLoading key="articles" /></PageLoadingBoundary>);
  expect(screen.getByTestId('page-icon')).toBe(icon);
  rerender(<PageLoadingBoundary>Failed</PageLoadingBoundary>);
  expect(screen.queryByRole('status')).toBeNull();
});

it('shares an indicator with nested routes and leaves the next visit independent', () => {
  const { rerender } = render(
    <PageLoadingBoundary><PageLoading label="route" /></PageLoadingBoundary>,
  );
  const icon = screen.getByTestId('page-icon');
  rerender(
    <PageLoadingBoundary>
      <PageLoadingBoundary><PageLoading label="files" /></PageLoadingBoundary>
    </PageLoadingBoundary>,
  );
  expect(screen.getByTestId('page-icon')).toBe(icon);
  expect(screen.getByText('files')).toBeVisible();
  rerender(<PageLoadingBoundary>Ready</PageLoadingBoundary>);
  expect(screen.queryByTestId('page-icon')).toBeNull();
  rerender(<PageLoadingBoundary><PageLoading /></PageLoadingBoundary>);
  expect(screen.getByTestId('page-icon')).not.toBe(icon);
});
