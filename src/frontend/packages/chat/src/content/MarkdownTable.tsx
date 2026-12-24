import { createContext, useContext, useRef, type ReactNode } from 'react';
import type { ExtraProps } from 'react-markdown';
import { CopyMessageAction } from '../components/CopyMessageAction';
import { useMarkdownServices } from './MarkdownServices';
import { copyTable } from './copyTable';
import { transformPrivateCitations } from './citationMarkers';
import type { ChatCitation } from './types';

interface TableSource { text: string; citations?: ChatCitation[] | null; lineStarts?: number[] }
/** The answer before preprocessing; `lineStarts` maps parsed lines to its lines (same numbers when absent). */
export const MarkdownSourceContext = createContext<TableSource>({ text: '' });
const CITATION_PLACEHOLDERS = /\[citation:\d+\]|\[citationref:[^\]]+\]/g;
/** The table's own Markdown, without the markers that only exist to render citation badges. */
function tableMarkdown({ text, citations, lineStarts }: TableSource, start: { line: number; column: number }, end: { line: number }) {
  const original = text.split(/\r\n|\r|\n/)
    .slice(lineStarts ? lineStarts[start.line - 1] : start.line - 1, lineStarts ? lineStarts[end.line] : end.line).join('\n');
  const [header, ...rows] = transformPrivateCitations(original, citations).transformedContent.split('\n');
  // Every row repeats the markers of the quotes around the table; a `>` beyond them is cell text.
  const quoteDepth = header.slice(0, start.column - 1).split('>').length - 1;
  const rowPrefix = new RegExp(`^(?:[ \\t]*>){0,${quoteDepth}}[ \\t]*`);
  return [header.slice(start.column - 1), ...rows.map(row => row.replace(rowPrefix, ''))]
    .join('\n').replace(CITATION_PLACEHOLDERS, '').trimEnd();
}

export function MarkdownTable({ node, children }: { children?: ReactNode } & ExtraProps) {
  const services = useMarkdownServices();
  const source = useContext(MarkdownSourceContext);
  const tableRef = useRef<HTMLTableElement>(null);
  const position = node?.position;
  const copy = async () => {
    const table = tableRef.current;
    if (!table) throw new Error('table is not mounted');
    const clone = table.cloneNode(true) as HTMLTableElement;
    clone.querySelectorAll('[data-citation-trigger]').forEach(badge => badge.remove());
    const markdown = position ? tableMarkdown(source, position.start, position.end) : clone.textContent ?? '';
    if (!await copyTable(clone.outerHTML, markdown)) throw new Error('copy failed');
  };
  return <div className={services.finePointer === false ? 'bs-md-table bs-md-table--touch' : 'bs-md-table'}>
    <table ref={tableRef}>{children}</table>
    <div className="bs-md-table__actions">
      <CopyMessageAction label={services.localize('shared:app_chat.copy_table')} copiedLabel={services.localize('shared:app_chat.copied')} onCopy={copy} />
    </div>
  </div>;
}

/** Stable image renderer: an inline one would remount (and re-resolve) on every render. */
export function MarkdownImage({ src, alt, title }: { src?: string; alt?: string; title?: string }) {
  const custom = useMarkdownServices().renderImage?.({ src, alt, title });
  return custom !== undefined ? <>{custom}</> : <img src={src} alt={alt} title={title} />;
}
