import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { inspectBundle } from './inspectBundle';
import { uploadBundle, publishBundle, readUpdates, saveUpdates, type Release } from '@/controllers/API/dshUpdates';
import { UpdatesPanel } from './UpdatesPanel';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('./inspectBundle', () => ({ inspectBundle: vi.fn() }));
vi.mock('@/controllers/API/dshUpdates', () => ({
  uploadBundle: vi.fn(), readUpdates: vi.fn(), saveUpdates: vi.fn(), publishBundle: vi.fn(),
}));
afterEach(() => { cleanup(); vi.resetAllMocks(); });

function mount(releases: Release[] = [], edition = 'standard') {
  vi.mocked(readUpdates).mockResolvedValue({ revision: 'r1', source: 'local', auto_check: true, update_edition: edition, releases });
  render(<QueryClientProvider client={new QueryClient()}><UpdatesPanel /></QueryClientProvider>);
}
it('switches only after confirmation and preserves automatic reminders', async () => {
  mount();
  fireEvent.click(await screen.findByText('desktopUpdate.official'));
  fireEvent.click(screen.getByText('desktopUpdate.cancel'));
  expect(saveUpdates).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('desktopUpdate.official'));
  fireEvent.click(screen.getByText('desktopUpdate.confirmSwitch'));
  await waitFor(() => expect(saveUpdates).toHaveBeenCalledWith('official', true, 'r1'));
});
it('warns that a custom edition cannot download or update from the public source', async () => {
  mount([], 'custom');
  fireEvent.click(await screen.findByText('desktopUpdate.official'));
  expect(screen.getByText('desktopUpdate.customDecision')).toBeInTheDocument();
  expect(screen.getByText('desktopUpdate.customReminder')).toBeInTheDocument();
  expect(screen.queryByText(/desktopUpdate.keep/)).toBeNull();
  expect(saveUpdates).not.toHaveBeenCalled();
  vi.mocked(readUpdates).mockResolvedValue({ revision: 'r2', source: 'official', auto_check: true, update_edition: 'custom', releases: [] });
  fireEvent.click(screen.getByText('desktopUpdate.confirmSwitch'));
  await screen.findByText('desktopUpdate.customResume');
  expect(screen.queryByText('desktopUpdate.useOfficial')).toBeNull();
  expect(screen.getByRole('switch')).toBeDisabled();
});
it('publishes against the reviewed previous release and shows conflicts without success', async () => {
  const release: Release = {
    id: 'previous', status: 'published', platform: 'windows', arch: 'x64', version: '1.0.0',
    created_at: '2026-12-22T12:00:00Z', published_at: '2026-12-22T12:00:00Z',
    name: 'previous.zip', note: 'release', installer: 'app.exe', upgrade: 'app.exe',
    manifest: 'latest.yml', blockmap: null, size: 123, download_url: '/api/v1/dsh/updates/latest/windows/x64/download',
  };
  mount([release, { ...release, name: 'next.zip', version: '1.0.1', id: 'next', status: 'draft', published_at: null, download_url: null }]);
  vi.mocked(publishBundle).mockRejectedValue(new Error('Conflict'));
  fireEvent.click(await screen.findByText('desktopUpdate.publish'));
  vi.mocked(readUpdates).mockResolvedValue({ revision: 'r2', source: 'official', auto_check: true, update_edition: 'standard', releases: [] });
  fireEvent.click(screen.getByRole('button', { name: 'desktopUpdate.confirmPublish' }));
  await screen.findByText('desktopUpdate.conflict');
  await screen.findByText('desktopUpdate.useOfficial');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(publishBundle).toHaveBeenCalledWith('next', 'previous', 'r1');
  expect(screen.queryByText('desktopUpdate.success')).toBeNull();
});

it('inspects the selected ZIP before accepting the edited draft and does not publish it', async () => {
  const file = new File(['data'], 'bundle.zip');
  const bundle = {
    name: file.name, size: file.size, platform: 'windows' as const, arch: 'x64' as const,
    version: '1.1.0', installer: 'desktop.exe', upgrade: 'desktop.exe', manifest: 'latest.yml',
    blockmap: null, note: 'before',
  };
  vi.mocked(inspectBundle).mockResolvedValue(bundle);
  mount([], 'test');
  fireEvent.click(await screen.findByText('desktopUpdate.upload'));
  fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [file] } });
  fireEvent.change(await screen.findByDisplayValue('before'), { target: { value: 'after' } });
  expect(uploadBundle).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('desktopUpdate.confirmUpload'));
  await waitFor(() => expect(uploadBundle).toHaveBeenCalledWith(file, 'after'));
  expect(publishBundle).not.toHaveBeenCalled();
});
