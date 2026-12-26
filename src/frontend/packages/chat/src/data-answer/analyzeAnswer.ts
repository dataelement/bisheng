import type { DrawnQuery } from './DataAnswerContext';
import { chooseQueries, markdownTables, matchTable } from './matchNumbers';
import { parseCalls, type DataCall, type QueryResult } from './queryResult';
import { shapeOf } from './resultShape';

export interface AnswerAnalysis {
  queries: QueryResult[];
  shares: (number[] | null)[];
  used: number[];
  drawn: DrawnQuery[];
  /** Drawn where the answer repeated the result as a table. */
  inline: Set<number>;
  /** Rows already on screen, drawn or in the model's own table. */
  visible: Set<number>;
  /** Drawn under the answer. */
  below: number[];
  /** Listed under the answer as the source of its numbers. */
  evidence: DrawnQuery[];
}

const MAX_BELOW = 2;

/** Decides what an answer shows of its query results; `null` when it has none to show. */
export function analyzeAnswer(content: string, calls: DataCall[]): AnswerAnalysis | null {
  const queries = parseCalls(calls);
  if (!queries.length) return null;
  const prose = content.replace(/```[\s\S]*?(?:```|$)/g, '');
  const matches = markdownTables(prose).flatMap((table) => matchTable(table, queries) ?? []);
  const all: DrawnQuery[] = queries.map((query, index) => {
    const own = matches.filter((match) => match.query === index);
    const titles = own.find((match) => match.whole)?.labels ?? own[0]?.labels ?? {};
    return {
      index, query, shape: shapeOf(query, own.some((match) => match.share)),
      labels: query.columns.map((name, column) => titles[column] || name),
    };
  });
  const shares = all.map(({ shape }) => (shape.kind === 'share' ? shape.shares : null));
  const used = [...new Set([...chooseQueries(prose, queries, shares), ...matches.map((match) => match.query)])].sort((a, b) => a - b);
  // A plain table stays as the model wrote it: it can be copied and downloaded there.
  const inline = new Set(matches.filter((match) => match.whole && all[match.query].shape.kind !== 'table').map((match) => match.query));
  const repeated = new Set(matches.map((match) => match.query));
  const below = /```echarts/.test(content) ? [] : used
    .filter((index) => !repeated.has(index) && all[index].shape.kind !== 'none').slice(-MAX_BELOW);
  const drawn = all.filter(({ index }) => inline.has(index) || below.includes(index));
  return {
    queries, shares, used, inline, below, drawn,
    visible: new Set([
      ...drawn.filter(({ shape }) => shape.kind !== 'lines').map(({ index }) => index),
      ...matches.filter((match) => match.whole && !inline.has(match.query)).map((match) => match.query),
    ]),
    evidence: (used.length ? used : [queries.length - 1]).map((index) => all[index]),
  };
}
