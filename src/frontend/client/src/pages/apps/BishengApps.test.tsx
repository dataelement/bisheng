import { act, render, screen } from '@testing-library/react';
import { PageLoading, PageLoadingBoundary } from '~/components/ui/icon/Loading/PageLoading';
import { BishengApps } from './BishengApps';

const mockState = { searchQuery: '', category: 'all', loading: true, refreshing: false, apps: [], fetchApps: jest.fn() };
jest.mock('./hooks/useAppCenter', () => ({ useAppCenter: () => mockState }));
jest.mock('./components/appCardMotion', () => ({ useAppCardLayout: () => ({}) }));
jest.mock('./components/AgentCard', () => ({ AgentCard: () => null }));
jest.mock('./components/AppCenterIntro', () => ({ AppCenterIntro: () => null }));
jest.mock('./components/AppSearchBar', () => ({ AppSearchBar: () => <input /> }));
jest.mock('./components/AgentNavigation', () => ({ AgentNavigation: () => <nav /> }));
jest.mock('./components/AppEmptyState', () => ({ AppEmptyState: () => <div>empty</div> }));
jest.mock('~/components/ModuleHome', () => ({ MODULE_HOME_BODY: '', MODULE_HOME_COLUMN: '' }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => <div data-testid="page-icon" /> }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, usePrefersMobileLayout: () => false }));
jest.mock('~/utils', () => ({ cn: (...names: string[]) => names.join(' ') }));

it('credits route loading time and keeps the app toolbar available until the first results', () => {
  jest.useFakeTimers();
  try {
    const { container, rerender } = render(<PageLoadingBoundary><PageLoading /></PageLoadingBoundary>);
    act(() => jest.advanceTimersByTime(200));
    rerender(<PageLoadingBoundary><BishengApps /></PageLoadingBoundary>);
    expect(screen.getByRole('navigation')).toBeVisible();
    expect(screen.getByRole('textbox')).toBeEnabled();
    expect(screen.queryByTestId('page-icon')).toBeNull();
    act(() => jest.advanceTimersByTime(99));
    expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
    act(() => jest.advanceTimersByTime(1));
    expect(screen.getByRole('status')).toHaveTextContent('com_list_loading');
    expect(container.querySelectorAll('.app-card')).toHaveLength(6);
    mockState.loading = false;
    rerender(<PageLoadingBoundary><BishengApps /></PageLoadingBoundary>);
    expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
    expect(screen.getByText('empty')).toBeVisible();
  } finally {
    mockState.loading = true;
    jest.useRealTimers();
  }
});

it('keeps the same visible route indicator until the first result without a second animation', () => {
  jest.useFakeTimers();
  try {
    const { container, rerender } = render(<PageLoadingBoundary><PageLoading /></PageLoadingBoundary>);
    act(() => jest.advanceTimersByTime(350));
    const indicator = screen.getByTestId('page-icon');
    rerender(<PageLoadingBoundary><BishengApps /></PageLoadingBoundary>);
    act(() => jest.advanceTimersByTime(500));
    expect(screen.getByTestId('page-icon')).toBe(indicator);
    expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
    mockState.loading = false;
    rerender(<PageLoadingBoundary><BishengApps /></PageLoadingBoundary>);
    expect(screen.queryByTestId('page-icon')).toBeNull();
    expect(screen.getByText('empty')).toBeVisible();
  } finally {
    mockState.loading = true;
    jest.useRealTimers();
  }
});

it('continues a visible startup layer even when the route itself resolved quickly', async () => {
  const layer = document.createElement('div');
  layer.id = 'brand-startup-layer';
  layer.style.opacity = '1';
  layer.setAttribute('data-active', '');
  document.body.appendChild(layer);
  jest.useFakeTimers();
  try {
    const { container, rerender } = render(<PageLoadingBoundary><BishengApps /></PageLoadingBoundary>);
    act(() => jest.advanceTimersByTime(500));
    expect(layer).toHaveAttribute('data-active');
    expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
    rerender(<PageLoadingBoundary>Ready</PageLoadingBoundary>);
    act(() => jest.runAllTicks());
    expect(layer).not.toHaveAttribute('data-active');
  } finally {
    layer.remove();
    jest.useRealTimers();
  }
});
