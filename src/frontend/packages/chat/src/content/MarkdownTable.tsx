import { createContext, useContext, useRef, type ReactNode } from 'react';
import type { ExtraProps } from 'react-markdown';
import { CopyMessageAction } from '../components/CopyMessageAction';
import { useMarkdownServices } from './MarkdownServices';
import { copyTable } from './copyTable';

/** The text react-markdown parsed; hast offsets point into it, not into the caller's content. */
export const MarkdownSourceContext = createContext('');
const CITATION_PLACEHOLDERS = /\[citation:\d+\]|\[citationref:[^\]]+\]/g;

export function MarkdownTable({ node, children }: { children?: ReactNode } & ExtraProps) {
  const services = useMarkdownServices();
  const source = useContext(MarkdownSourceContext);
  const tableRef = useRef<HTMLTableElement>(null);
  const start = node?.position?.start.offset;
  const end = node?.position?.end.offset;
  const copy = async () => {
    const table = tableRef.current;
    if (!table) throw new Error('table is not mounted');
    const clone = table.cloneNode(true) as HTMLTableElement;
    clone.querySelectorAll('[data-citation-trigger]').forEach(badge => badge.remove());
    const markdown = start != null && end != null ? source.slice(start, end) : clone.textContent ?? '';
    if (!await copyTable(clone.outerHTML, markdown.replace(CITATION_PLACEHOLDERS, ''))) throw new Error('copy failed');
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
