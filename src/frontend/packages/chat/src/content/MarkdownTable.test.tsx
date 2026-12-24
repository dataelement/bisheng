import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ChatMarkdown } from './ChatMarkdown';
import type { MarkdownServices } from './types';
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
function services(extra: Partial<MarkdownServices> = {}): MarkdownServices {
  return { localize: key => key, copyText: vi.fn(), getCitationDetail: vi.fn().mockResolvedValue(null), resolveCitationDetails: vi.fn().mockResolvedValue([]),
    getCitationUnresolvedReason: () => undefined, renderDocumentPreview: vi.fn().mockReturnValue(null), loadDiagramLibrary: vi.fn(), finePointer: true, ...extra };
}
/** jsdom has no execCommand; emulate the browser firing a copy event and capture what was written. */
function captureClipboard() {
  const written: Record<string, string> = {};
  document.execCommand = vi.fn(() => {
    const event = new Event('copy', { cancelable: true }) as ClipboardEvent;
    Object.defineProperty(event, 'clipboardData', { value: { setData: (type: string, value: string) => { written[type] = value; } } });
    document.dispatchEvent(event);
    return true;
  });
  return written;
}
const TWO_TABLES = 'Intro\n\n| A | B |\n| - | - |\n| **1** | 2 |\n\nMiddle\n\n| C |\n| - |\n| 3 |';

it('copies only the clicked table, as HTML and as its Markdown source', async () => {
  const written = captureClipboard();
  render(<ChatMarkdown services={services()} content={TWO_TABLES} />);
  const buttons = screen.getAllByRole('button', { name: 'shared:app_chat.copy_table' });
  expect(buttons).toHaveLength(2);
  fireEvent.click(buttons[1]);
  await waitFor(() => expect(written['text/plain']).toBe('| C |\n| - |\n| 3 |'));
  expect(written['text/html']).toMatch(/^<table>.*<td>3<\/td>.*<\/table>$/s);
  expect(written['text/html']).not.toContain('copy_table');
  fireEvent.click(buttons[0]);
  await waitFor(() => expect(written['text/plain']).toBe('| A | B |\n| - | - |\n| **1** | 2 |'));
  expect(written['text/html']).toContain('<strong>1</strong>');
  await waitFor(() => expect(buttons[0].getAttribute('aria-label')).toBe('shared:app_chat.copied'));
});

it('leaves citation badges and placeholders out of both formats', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  const written = captureClipboard();
  render(<ChatMarkdown services={services()} content={'| Fact |\n| - |\n| sky is blue\ue200knowledgesearch_file:1\ue202 |'} />);
  fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.copy_table' }));
  await waitFor(() => expect(written['text/plain']).toBe('| Fact |\n| - |\n| sky is blue |'));
  expect(written['text/html']).not.toContain('data-citation');
  expect(written['text/html']).toContain('sky is blue');
});

it.each([
  ['a formula', '| F |\n| - |\n| \\(x+1\\) |'],
  ['dollar amounts', '| Price |\n| - |\n| $5 and $10 |'],
  ['an escaped pipe', '| A | B |\n| - | - |\n| a \\| b | `c` |'],
  ['a table that is still streaming', '| A | B |\n| - | - |\n| 1'],
])('copies %s exactly as the answer wrote it', async (_name, table) => {
  const written = captureClipboard();
  const before = 'Sum \\(a\\) costs $5\ue200knowledgesearch_file:1\ue202\n\n\\[\ny\n\\]\n\n';
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  render(<ChatMarkdown services={services()} content={before + table} />);
  fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.copy_table' }));
  await waitFor(() => expect(written['text/plain']).toBe(table));
  const html = document.createElement('div'); html.innerHTML = written['text/html'];
  expect(html.querySelectorAll('tr')).toHaveLength(2);
  const columns = html.querySelectorAll('th').length;
  expect(html.querySelectorAll('td')).toHaveLength(columns);
});

it('copies each of several tables from its own place, after a citation that spans lines too', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  const written = captureClipboard();
  const second = '| B |\n| - |\n| \\(y\\) |';
  const { rerender } = render(<ChatMarkdown services={services()} content={`| A |\n| - |\n| \\(x\\)\ue200knowledgesearch_file:1\ue202 |\n\nThen\n\n${second}`} />);
  const buttons = screen.getAllByRole('button', { name: 'shared:app_chat.copy_table' });
  fireEvent.click(buttons[0]);
  await waitFor(() => expect(written['text/plain']).toBe('| A |\n| - |\n| \\(x\\) |'));
  fireEvent.click(buttons[1]);
  await waitFor(() => expect(written['text/plain']).toBe(second));
  rerender(<ChatMarkdown services={services()} content={'Bad\ue200a\n\nb\ue202\n\n| C |\n| - |\n| 3 |'} />);
  fireEvent.click(screen.getByRole('button', { name: /copy_table|copied/ }));
  await waitFor(() => expect(written['text/plain']).toBe('| C |\n| - |\n| 3 |'));
});

it.each([
  ['a quote', '> Intro\n>\n> | A | B |\n> | - | - |\n> | \\(x\\) | 2 |', '| A | B |\n| - | - |\n| \\(x\\) | 2 |'],
  ['nested quotes written without spaces', '>> | A |\n>>| - |\n> > | 1 |', '| A |\n| - |\n| 1 |'],
  ['a quote in a list', '- > | A |\n  > | - |\n  > | 1 |', '| A |\n| - |\n| 1 |'],
  ['a list', '- Item\n\n  | A |\n  | - |\n  | 1 |', '| A |\n| - |\n| 1 |'],
  ['a quote whose cell starts with >', '> | A |\n> | - |\n> | > 1 |', '| A |\n| - |\n| > 1 |'],
  ['CRLF text', '> | A |\r\n> | - |\r\n> | 1 |', '| A |\n| - |\n| 1 |'],
])('copies a table inside %s so that it is still one table when pasted', async (_name, content, expected) => {
  const written = captureClipboard();
  render(<ChatMarkdown services={services()} content={content} />);
  fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.copy_table' }));
  await waitFor(() => expect(written['text/plain']).toBe(expected));
  cleanup();
  const { container } = render(<ChatMarkdown services={services()} content={written['text/plain']} />);
  expect(container.querySelectorAll('table')).toHaveLength(1);
  expect(container.querySelectorAll('tr')).toHaveLength(2);
});

it.each([
  ['before the table', 'Bad\ue200a\n\nb\ue202\n\n| C |\n| - |\n| \\(x+1\\) |\n\nEnd', '| C |\n| - |\n| \\(x+1\\) |'],
  ['before the table in CRLF text', 'Bad\ue200a\r\n\r\nb\ue202\r\n\r\n| C |\r\n| - |\r\n| \\(x+1\\) |', '| C |\n| - |\n| \\(x+1\\) |'],
  ['before a quoted table', '\ue200a\nb\ue202\n\n> | C |\n> | - |\n> | \\(x+1\\) |', '| C |\n| - |\n| \\(x+1\\) |'],
  ['inside a cell', '| C |\n| - |\n| \\(x+1\\)\ue200a\nb\ue202 |\n| 2 |\n\nEnd', '| C |\n| - |\n| \\(x+1\\) |\n| 2 |'],
  ['after the table', '| C |\n| - |\n| \\(x+1\\) |\n\nBad\ue200a\n\nb\ue202', '| C |\n| - |\n| \\(x+1\\) |'],
])('copies the original formula when a malformed citation spans lines %s', async (_name, content, expected) => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  const written = captureClipboard();
  render(<ChatMarkdown services={services()} content={content} />);
  fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.copy_table' }));
  await waitFor(() => expect(written['text/plain']).toBe(expected));
});

it('falls back to the Clipboard API when the copy event is unavailable', async () => {
  document.execCommand = vi.fn(() => false);
  const write = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('ClipboardItem', class { constructor(public items: Record<string, Blob>) {} });
  vi.stubGlobal('navigator', { clipboard: { write } });
  render(<ChatMarkdown services={services()} content={'| A |\n| - |\n| 1 |'} />);
  fireEvent.click(screen.getByRole('button', { name: 'shared:app_chat.copy_table' }));
  await waitFor(() => expect(write).toHaveBeenCalledTimes(1));
  const item = write.mock.calls[0][0][0] as { items: Record<string, Blob> };
  expect(Object.keys(item.items).sort()).toEqual(['text/html', 'text/plain']);
  expect(item.items['text/plain'].type).toBe('text/plain');
  expect(item.items['text/html'].size).toBeGreaterThan(0);
});

it('does not report success when no clipboard path works', async () => {
  document.execCommand = vi.fn(() => false);
  vi.stubGlobal('navigator', {});
  render(<ChatMarkdown services={services()} content={'| A |\n| - |\n| 1 |'} />);
  const button = screen.getByRole('button', { name: 'shared:app_chat.copy_table' });
  fireEvent.click(button);
  await waitFor(() => expect(document.execCommand).toHaveBeenCalled());
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(button.getAttribute('aria-label')).toBe('shared:app_chat.copy_table');
});

it('keeps the copy button visible on touch devices and hover-revealed otherwise', () => {
  const { container, rerender } = render(<ChatMarkdown services={services({ finePointer: false })} content={'| A |\n| - |\n| 1 |'} />);
  expect(container.querySelector('.bs-md-table')?.classList.contains('bs-md-table--touch')).toBe(true);
  rerender(<ChatMarkdown services={services({ finePointer: true })} content={'| A |\n| - |\n| 1 |'} />);
  expect(container.querySelector('.bs-md-table')?.classList.contains('bs-md-table--touch')).toBe(false);
});

it('lets the host replace images and keeps the default image otherwise', () => {
  const renderImage = vi.fn(({ src }: { src?: string }) => src === 'charts/a.png' ? <span data-testid="hosted">{src}</span> : undefined);
  const { container } = render(<ChatMarkdown services={services({ renderImage })} content={'![a](charts/a.png) ![b](https://x.test/b.png)'} />);
  expect(screen.getByTestId('hosted').textContent).toBe('charts/a.png');
  expect(container.querySelector('img')?.getAttribute('src')).toBe('https://x.test/b.png');
});

it('hands a cited document to onOpenSourcePreview instead of the citation panel or drawer', async () => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} unobserve() {} });
  const detail = { citationId: 'knowledgesearch_file', type: 'knowledgeSearch', itemId: '1', sourcePayload: { documentName: 'Doc', items: [{ itemId: '1', content: 'chunk' }] } };
  const api = services({ getCitationDetail: vi.fn().mockResolvedValue(detail), resolveCitationDetails: vi.fn().mockResolvedValue([detail]) });
  const onOpenSourcePreview = vi.fn(); const onOpenCitationPanel = vi.fn();
  render(<ChatMarkdown services={api} citations={[detail]} content={'Fact\ue200knowledgesearch_file:1\ue202'}
    onOpenSourcePreview={onOpenSourcePreview} onOpenCitationPanel={onOpenCitationPanel} />);
  fireEvent.click(screen.getByText('1'));
  await waitFor(() => expect(onOpenSourcePreview).toHaveBeenCalledWith(expect.objectContaining({ detail: expect.objectContaining({ citationId: 'knowledgesearch_file' }) })));
  expect(onOpenCitationPanel).not.toHaveBeenCalled();
  expect(api.renderDocumentPreview).toHaveBeenLastCalledWith(null, expect.any(Function));
});
