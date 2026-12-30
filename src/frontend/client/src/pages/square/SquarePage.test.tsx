import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ModuleCardSkeletons } from '~/components/ModuleHome/ModuleCardSkeletons';
import { PageLoadingBoundary } from '~/components/ui/icon/Loading/PageLoading';
import { SquarePage } from './SquarePage';
import { SQUARE_TYPES, type SquareType } from './squarePaths';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, usePrefersMobileLayout: () => false }));
jest.mock('~/hooks/useElementSize', () => ({ useElementSize: () => ({ width: 1000 }) }));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetBsConfig: () => ({ data: { applicationCenterWelcomeMessage: 'Test banner' } }) }));
jest.mock('~/utils', () => ({ cn: (...names: string[]) => names.filter(Boolean).join(' ') }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => <div data-testid="spinner" /> }));
const mockTypes = SQUARE_TYPES.map(type => ({ type, label: type }));
jest.mock('./useSquareTypes', () => ({ useSquareTypes: () => mockTypes }));
jest.mock('~/pages/knowledge/KnowledgeSquarePane', () => ({ KnowledgeSquarePane: () => <MockPane /> }));
jest.mock('~/pages/Subscription/ChannelSquarePane', () => ({ ChannelSquarePane: () => <MockPane /> }));
jest.mock('~/pages/apps/explore', () => ({ ExplorePlaza: () => <MockPane /> }));
jest.mock('~/pages/skills/SkillSquarePane', () => ({ SkillSquarePane: () => <MockPane /> }));

let pendingCode: Promise<void> | undefined;
let resolveCode: () => void;
let dataReady: boolean;

function MockPane() {
  if (pendingCode) throw pendingCode;
  return dataReady ? <p>Ready</p> : <ModuleCardSkeletons kind="space" />;
}

function square(type: SquareType = 'knowledge') {
  return (
    <MemoryRouter initialEntries={['/square?type=' + type]}>
      <PageLoadingBoundary><SquarePage /></PageLoadingBoundary>
    </MemoryRouter>
  );
}

async function finishCode() {
  await act(async () => {
    pendingCode = undefined;
    resolveCode();
  });
}

beforeEach(() => {
  jest.useFakeTimers();
  dataReady = false;
  pendingCode = new Promise(resolve => { resolveCode = resolve; });
});
afterEach(() => { jest.useRealTimers(); });

it.each(SQUARE_TYPES)('uses the %s card layout while its chunk is pending', async (type) => {
  const { container } = render(square(type));
  act(() => jest.advanceTimersByTime(299));
  expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
  act(() => jest.advanceTimersByTime(1));
  expect(screen.queryByTestId('spinner')).toBeNull();
  expect(screen.getByRole('status')).toHaveAccessibleName('com_list_loading');
  const cards = { knowledge: '.rounded-3xl', channel: '.channel-card', apps: '.app-card', skills: '.min-h-32' };
  expect(container.querySelectorAll(cards[type])).toHaveLength(6);
  const heading = screen.getByRole('heading', { level: 1 });
  if (type === 'apps') expect(heading).toHaveTextContent('Test banner');
  dataReady = true;
  await finishCode();
  expect(screen.getByText('Ready')).toBeVisible();
  expect(screen.queryByRole('status')).toBeNull();
});

it.each([200, 450])('shares one deadline across %i ms of code loading and the first request', async (duration) => {
  const { container, rerender } = render(square());
  act(() => jest.advanceTimersByTime(duration));
  await finishCode();
  if (duration < 300) {
    act(() => jest.advanceTimersByTime(299 - duration));
    expect(screen.queryByRole('status')).toBeNull();
    act(() => jest.advanceTimersByTime(1));
  }
  expect(screen.queryByTestId('spinner')).toBeNull();
  expect(screen.getByRole('status')).toHaveAccessibleName('com_list_loading');
  expect(container.querySelectorAll('.rounded-3xl')).toHaveLength(6);
  dataReady = true;
  rerender(square());
  expect(screen.queryByRole('status')).toBeNull();
  expect(screen.getByText('Ready')).toBeVisible();
});

it('starts a fresh delay on tab change and skips feedback for a fast result', async () => {
  const { container } = render(square());
  act(() => jest.advanceTimersByTime(350));
  fireEvent.click(screen.getByText('channel'));
  expect(container.querySelector('[data-slot="skeleton"]')).toBeNull();
  act(() => jest.advanceTimersByTime(120));
  dataReady = true;
  await finishCode();
  act(() => jest.advanceTimersByTime(300));
  expect(screen.getByText('Ready')).toBeVisible();
  expect(screen.queryByRole('status')).toBeNull();
});
