import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { resolveExternalApp } from '~/api/apps';
import ExternalAppEntry from './ExternalAppEntry';

jest.mock('~/api/apps', () => ({ resolveExternalApp: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('react-router-dom', () => ({ useParams: () => ({ id: 'reports' }) }));

const resolve = jest.mocked(resolveExternalApp);

it('opens the authorized target and removes its referrer policy on unmount', async () => {
  const original = window.location.href;
  resolve.mockResolvedValueOnce(original + '#reports');
  const { unmount } = render(<ExternalAppEntry />);
  await waitFor(() => expect(window.location.hash).toBe('#reports'));
  expect(resolve).toHaveBeenCalledWith('reports');
  const meta = document.head.querySelector('meta[name="referrer"][content="no-referrer"]');
  expect(meta).not.toBeNull();
  unmount();
  expect(meta?.isConnected).toBe(false);
  window.history.replaceState(null, '', original);
});

it.each(['javascript:alert(1)', 'invalid', 'https://demo@example.test/', 'https://:sample@example.test/', null])('stops navigation on invalid or denied result %s', async (url) => {
  if (url) resolve.mockResolvedValueOnce(url);
  else resolve.mockRejectedValueOnce(new Error('denied'));
  const original = window.location.href;
  render(<ExternalAppEntry />);
  await screen.findByText('com_app.external_unavailable');
  expect(window.location.href).toBe(original);
});
