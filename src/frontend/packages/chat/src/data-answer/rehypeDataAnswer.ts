import { cellsFor, findNumbers, matchTable } from './matchNumbers';
import type { QueryResult } from './queryResult';

interface Node {
  type?: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: Node[];
}

export interface MarkOptions {
  queries: QueryResult[];
  shares: (number[] | null)[];
  /** Queries whose cells may be marked. */
  used: number[];
  /** Queries drawn where the answer repeated them as a table. */
  inline: Set<number>;
  label: (text: string) => string;
}

export const RESULT_TAG = 'data-result';
const SKIPPED = new Set(['code', 'pre', 'a', 'button', 'math', 'citation', 'svg', 'artifact']);

const textOf = (node: Node): string => node.value ?? (node.children ?? []).map(textOf).join('');

function tableCells(table: Node): string[][] {
  const rows: string[][] = [];
  const walk = (node: Node) => {
    if (node.tagName === 'tr') {
      rows.push((node.children ?? []).filter((cell) => cell.tagName === 'td' || cell.tagName === 'th').map(textOf));
    } else node.children?.forEach(walk);
  };
  walk(table);
  return rows;
}

/** Marks traceable numbers and swaps a repeated result table for the drawn result. */
export function rehypeDataAnswer({ queries, shares, used, inline, label }: MarkOptions) {
  return (tree: Node) => {
    const placed = new Set<number>();
    const mark = (value: string): Node[] | null => {
      const out: Node[] = [];
      let from = 0;
      for (const token of findNumbers(value)) {
        const keys = used.flatMap((index) => cellsFor(token, queries[index], index, shares[index]));
        if (!keys.length) continue;
        const shown = value.slice(token.start, token.end);
        if (token.start > from) out.push({ type: 'text', value: value.slice(from, token.start) });
        out.push({
          type: 'element', tagName: 'button',
          properties: { type: 'button', className: ['data-number'], dataC: keys.join(' '), ariaLabel: label(shown) },
          children: [{ type: 'text', value: shown }],
        });
        from = token.end;
      }
      if (!out.length) return null;
      if (from < value.length) out.push({ type: 'text', value: value.slice(from) });
      return out;
    };
    const walk = (parent: Node) => {
      parent.children = parent.children?.flatMap((node) => {
        if (node.type === 'text') return mark(node.value ?? '') ?? [node];
        if (node.type !== 'element' || SKIPPED.has(node.tagName ?? '')) return [node];
        if (node.tagName === 'table') {
          const match = matchTable(tableCells(node), queries);
          if (match?.whole && inline.has(match.query) && !placed.has(match.query)) {
            placed.add(match.query);
            return [{ type: 'element', tagName: RESULT_TAG, properties: { dataQuery: String(match.query) }, children: [] }];
          }
        }
        walk(node);
        return [node];
      });
    };
    walk(tree);
  };
}
