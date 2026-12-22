// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { FilePreviewToolbar } from './FilePreviewToolbar';
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
afterEach(cleanup);
it('shares the knowledge reader controls without a chat surface', () => {
  const onDownload=vi.fn(), onZoomIn=vi.fn(), onZoomOut=vi.fn();
  render(<FilePreviewToolbar fileName="report.txt" hideFileName onDownload={onDownload} onZoomIn={onZoomIn} onZoomOut={onZoomOut}/>);
  fireEvent.click(screen.getByRole('button',{name:'app_chat.download'}));
  fireEvent.click(screen.getByRole('button',{name:'app_chat.zoom_in'}));
  fireEvent.click(screen.getByRole('button',{name:'app_chat.zoom_out'}));
  expect(onDownload).toHaveBeenCalledOnce();
  expect(onZoomIn).toHaveBeenCalledOnce();
  expect(onZoomOut).toHaveBeenCalledOnce();
  expect(screen.queryByRole('textbox')).toBeNull();
});
it('keeps the existing zoom bounds', () => {
  const view=render(<FilePreviewToolbar fileName="report.txt" zoomLevel={25}/>);
  expect((screen.getByRole('button',{name:'app_chat.zoom_out'}) as HTMLButtonElement).disabled).toBe(true);
  view.rerender(<FilePreviewToolbar fileName="report.txt" zoomLevel={500}/>);
  expect((screen.getByRole('button',{name:'app_chat.zoom_in'}) as HTMLButtonElement).disabled).toBe(true);
});

it('keeps the generated-file title, zoom, download and close on one toolbar row', () => {
  const onClose = vi.fn();
  render(<FilePreviewToolbar fileName="report.docx" onDownload={vi.fn()} onClose={onClose} />);
  const row = screen.getByText('report.docx').closest('[data-slot="file-preview-toolbar"]');
  expect(row).not.toBeNull();
  for (const name of ['zoom_in', 'zoom_out', 'download', 'close']) {
    expect(screen.getByRole('button', { name: `app_chat.${name}` }).closest('[data-slot="file-preview-toolbar"]')).toBe(row);
  }
  fireEvent.click(screen.getByRole('button', { name: 'app_chat.close' }));
  expect(onClose).toHaveBeenCalledOnce();
});
