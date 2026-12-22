import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DshDesktopPanel } from './DshDesktopPanel';
import { getDshBrowserConfig, getDshCredits, getDshUsageSummary } from '~/api/dsh';
import type { DshCredits, DshUsageTimeSummary } from '~/api/dsh';

jest.mock('~/api/dsh', () => ({ getDshBrowserConfig: jest.fn(), getDshUsageSummary: jest.fn(), getDshCredits: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, useAuthContext: () => ({ user: { id: '20' } }) }));
jest.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, values?: Record<string, unknown>) => values ? `${key} ${JSON.stringify(values)}` : key, i18n: { language: 'en' } }) }));
jest.mock('@bisheng/ui', () => ({ Modal: () => null, Button: ({ children, onClick }: { children: React.ReactNode; onClick?: () => void }) => <button onClick={onClick}>{children}</button> }));
const metrics = { message_count: 2, qa_count: 2, failed_count: 0, cancelled_count: 0, running_count: 0, usage_unknown_count: 0, recorded_usage_count: 2, missing_usage_count: 0, input_tokens: 60, output_tokens: 40, total_tokens: 100 };
const summary: DshUsageTimeSummary = { start_at: '2025-09-18T00:00:00+08:00', end_at: '2026-09-17T12:00:00+08:00', timezone: 'Asia/Shanghai', granularity: 'day', totals: metrics, points: [{ ...metrics, start_at: '2026-09-17T00:00:00+08:00', end_at: '2026-09-17T12:00:00+08:00' }] };
function show(downloadUrl: string | null = null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: 0 } }, logger: { log: () => undefined, warn: console.warn, error: () => undefined } });
  return render(<QueryClientProvider client={client}><DshDesktopPanel downloadUrl={downloadUrl} launchUrl="dsh-desktop://login" /></QueryClientProvider>);
}
const credits: DshCredits = { limit: '1000', used: '100.51272', remaining: '899.48728', reset_at: '2026-11-30T16:00:00Z', billing_timezone: 'Asia/Shanghai', unlimited: false };
beforeEach(() => { jest.mocked(getDshUsageSummary).mockResolvedValue(summary); jest.mocked(getDshCredits).mockResolvedValue(credits); });
it('renders the annual calendar and synchronizes metric totals and tooltip', async () => {
  show();
  const calendar = await screen.findByRole('list', { name: 'dsh.tokenActivity' });
  expect(within(calendar).getAllByRole('button')).toHaveLength(365);
  expect(calendar).toHaveAttribute('data-rows', '7');
  const today = within(calendar).getAllByRole('button').at(-1)!;
  expect(today).toHaveStyle({ width: '12px', height: '12px' });
  fireEvent.pointerEnter(today);
  expect(screen.getByRole('tooltip')).toHaveTextContent('100');
  fireEvent.pointerLeave(calendar);
  fireEvent.click(screen.getByRole('button', { name: 'dsh.messageCount' }));
  expect(screen.getByRole('list', { name: 'dsh.messageActivity' })).toHaveAttribute('data-heatmap-metric', 'messages');
  expect(document.querySelector('[data-usage-totals]')).toHaveTextContent('2');
  for (const key of ['dsh_intro', 'dsh_download_help', 'dsh_sessions', 'dsh_quota_help', 'dsh_month_usage']) expect(screen.queryByText(key)).toBeNull();
});
it('uses the configured download link', async () => {
  const launch = jest.spyOn(window, 'open').mockImplementation(() => null);
  jest.mocked(getDshBrowserConfig).mockResolvedValueOnce({
    enabled: true, management_enabled: true, launch_url: 'dsh-desktop://login', download_url: 'https://downloads.example.org/dsh.dmg',
  });
  show('https://stale.example.org/');
  await screen.findByRole('list');
  fireEvent.click(screen.getByRole('button', { name: 'dsh_download' }));
  await waitFor(() => expect(launch).toHaveBeenCalledWith('https://downloads.example.org/dsh.dmg', '_blank', 'noopener,noreferrer'));
});
it('never opens cached URLs after switching to internal updates or when refresh fails', async () => {
  const launch = jest.spyOn(window, 'open').mockImplementation(() => null);
  jest.mocked(getDshBrowserConfig).mockResolvedValueOnce({
    enabled: true, management_enabled: true, launch_url: 'dsh-desktop://login', download_url: 'https://legacy.example.org/',
    update_source: 'local', update_targets: [],
  }).mockRejectedValueOnce(new Error('offline'));
  show('https://legacy.example.org/');
  fireEvent.click(screen.getByText('dsh_download'));
  await screen.findByText('desktopDownload.missing');
  fireEvent.click(screen.getByText('dsh_download'));
  await screen.findByText('desktopDownload.unavailable');
  expect(launch).not.toHaveBeenCalled();
});
it.each([
  ['https://downloads.example.org/dsh.dmg', 'dsh.launchHelp'],
  [null, 'dsh.launchHelpNoDownload'],
])('offers launch guidance with download URL %s without opening a download automatically', async (downloadUrl, helpKey) => {
  const originalLocation = window.location;
  const assign = jest.fn();
  const openWindow = jest.spyOn(window, 'open').mockImplementation(() => null);
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { origin: 'http://localhost:3080', assign },
  });
  try {
    show(downloadUrl);
    await screen.findByRole('list');
    expect(screen.queryByText(helpKey!)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'dsh_open' }));
    expect(assign).toHaveBeenCalledWith('dsh-desktop://login?server=http%3A%2F%2Flocalhost%3A3080');
    expect(screen.getByRole('status')).toHaveTextContent(helpKey!);
    expect(openWindow).not.toHaveBeenCalled();
  } finally {
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
  }
});
it('keeps usage unavailable distinct from zero', async () => {
  const unknown = { ...metrics, total_tokens: null, input_tokens: null, output_tokens: null, recorded_usage_count: 0, missing_usage_count: 2 };
  jest.mocked(getDshUsageSummary).mockResolvedValue({ ...summary, totals: unknown, points: [{ ...summary.points[0], ...unknown }] });
  show();
  await screen.findByText('dsh.unavailable');
  expect(screen.getByRole('status')).toHaveTextContent('dsh.missingUsageCount');
  expect(document.querySelector('[data-usage-unknown="true"]')).toBeInTheDocument();
  expect(screen.queryByText('dsh_download')).toBeNull();
});
it('allows retry after a summary request fails', async () => {
  jest.mocked(getDshUsageSummary).mockRejectedValueOnce(new Error('offline'));
  show();
  await screen.findByRole('alert');
  fireEvent.click(screen.getByText('dsh_retry'));
  await screen.findByRole('list');
  await waitFor(() => expect(getDshUsageSummary).toHaveBeenCalledTimes(2));
});

it('F016: shows this month\'s credits with two decimals and the Beijing reset date', async () => {
  show();
  const card = await screen.findByRole('region', { name: 'dsh.creditsTitle' });
  expect(within(card).getByText('899.49')).toBeInTheDocument();
  expect(card).toHaveTextContent('dsh.creditsDetail {"limit":"1,000","used":"100.51"}');
  // 2026-11-30T16:00Z is midnight on 1 December in Beijing.
  expect(card).toHaveTextContent('dsh.creditsReset {"date":"December 1"}');
  expect(await screen.findByRole('list', { name: 'dsh.tokenActivity' })).toBeInTheDocument();
});
it('F016: says unlimited instead of a remaining figure when no allowance applies', async () => {
  jest.mocked(getDshCredits).mockResolvedValue({ ...credits, unlimited: true, remaining: null, limit: '0' });
  show();
  const card = await screen.findByRole('region', { name: 'dsh.creditsTitle' });
  expect(within(card).getByText('dsh.creditsUnlimited')).toBeInTheDocument();
  expect(card).toHaveTextContent('dsh.creditsUsedOnly {"used":"100.51"}');
});
it('F016: a credits failure keeps the usage chart and offers its own retry', async () => {
  jest.mocked(getDshCredits).mockRejectedValueOnce(new Error('offline'));
  show();
  expect(await screen.findByRole('list', { name: 'dsh.tokenActivity' })).toBeInTheDocument();
  const alert = await screen.findByRole('alert');
  fireEvent.click(within(alert).getByText('dsh_retry'));
  expect(await screen.findByRole('region', { name: 'dsh.creditsTitle' })).toBeInTheDocument();
  expect(getDshCredits).toHaveBeenCalledTimes(2);
});
