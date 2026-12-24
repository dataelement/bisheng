/**
 * Writes one table as HTML (keeps cells when pasted into spreadsheets) and as its
 * Markdown source. The copy-event path works on plain-http deployments, where
 * `navigator.clipboard` does not exist; the Clipboard API is only the fallback.
 */
export async function copyTable(html: string, text: string): Promise<boolean> {
  let written = false;
  const onCopy = (event: ClipboardEvent) => {
    if (!event.clipboardData) return;
    event.clipboardData.setData('text/html', html);
    event.clipboardData.setData('text/plain', text);
    event.preventDefault();
    written = true;
  };
  document.addEventListener('copy', onCopy);
  try { document.execCommand('copy'); } catch { /* Fall back to the Clipboard API below. */ } finally { document.removeEventListener('copy', onCopy); }
  if (written) return true;
  if (typeof ClipboardItem === 'undefined' || !navigator.clipboard?.write) return false;
  await navigator.clipboard.write([new ClipboardItem({
    'text/html': new Blob([html], { type: 'text/html' }),
    'text/plain': new Blob([text], { type: 'text/plain' }),
  })]);
  return true;
}
