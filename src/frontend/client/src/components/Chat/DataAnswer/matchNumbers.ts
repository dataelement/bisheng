import { isNumeric, type QueryResult } from './queryResult';
import { cellKey, sharesOf } from './resultShape';

export interface NumberToken { start: number; end: number; value: number; decimals: number; digits: number; unit: string }

const TOKEN = /[-−]?\d[\d,]*(?:\.\d+)?/g;
const UNIT = /^\s*(万|亿|億|%|％)/;
const SCALE: Record<string, number> = { 万: 1e4, 亿: 1e8, 億: 1e8 };

/** Numbers worth tracing: no years, dates, ordinals, or numbers short enough to match by chance. */
export function findNumbers(text: string): NumberToken[] {
  const tokens: NumberToken[] = [];
  for (const match of text.matchAll(TOKEN)) {
    const raw = match[0].replace(/,+$/, '');
    let start = match.index ?? 0;
    const end = start + raw.length;
    const after = text.slice(end);
    // Part of a date, a version, a time or a code.
    if (/[\w./:]$/.test(text.slice(0, start)) || /^(?:[-/:.]?\d|[A-Za-z_]|\s*[年月日号季])/.test(after)) continue;
    if (/^-/.test(raw) && /\S$/.test(text.slice(0, start)) && /[\d年月日]$/.test(text.slice(0, start))) continue;
    // The dash of a range (52 万 -108 万) is no sign.
    if (/^[-−]/.test(raw) && /[\d万亿億%％元]\s*$/.test(text.slice(0, start))) start += 1;
    const plain = raw.replace(/[-−,]/g, '');
    const [whole, fraction = ''] = plain.split('.');
    const digits = (whole + fraction).replace(/^0+/, '').length;
    const unit = UNIT.exec(after);
    if (digits < 3) continue;
    if (!unit && !fraction && !raw.includes(',') && /^(?:19|20)\d{2}$/.test(plain)) continue;
    tokens.push({
      start, end: end + (unit?.[0].length ?? 0), value: Number(plain), decimals: fraction.length, digits,
      unit: unit?.[1].replace('％', '%') ?? '',
    });
  }
  return tokens;
}

/** Equal once rounded to the decimals the text shows. Short whole numbers must be exact. */
function same(token: NumberToken, value: number): boolean {
  const scaled = token.unit in SCALE;
  const tolerance = token.decimals || scaled || token.digits > 3 ? 0.5 * 10 ** -token.decimals : 0;
  return Math.abs(Math.abs(value) - token.value) <= tolerance * (1 + 1e-6) + 1e-9;
}

export function matchesCell(token: NumberToken, value: string, column: string): boolean {
  if (!isNumeric(value)) return false;
  const number = Number(value);
  if (token.unit === '%') return same(token, number * 100) || same(token, number);
  if (!token.unit) return same(token, number);
  return same(token, number / SCALE[token.unit]) || (column.includes(token.unit) && same(token, number));
}

/** Every cell the number may come from. `shares` holds the percentages the page derived. */
export function cellsFor(token: NumberToken, query: QueryResult, index: number, shares?: number[] | null): string[] {
  const keys: string[] = [];
  query.rows.forEach((row, r) => row.forEach((value, c) => {
    if (query.kinds[c] === 'number' && matchesCell(token, value, query.columns[c])) keys.push(cellKey(index, r, c));
  }));
  if (shares && token.unit === '%') {
    shares.forEach((share, r) => { if (same(token, share)) keys.push(cellKey(index, r, query.columns.length)); });
  }
  return keys;
}

/** The fewest queries that explain the numbers in the answer; the later one wins a tie. */
export function chooseQueries(text: string, queries: QueryResult[], shares: (number[] | null)[]): number[] {
  let open = findNumbers(text).map((token) =>
    new Set(queries.flatMap((query, index) => (cellsFor(token, query, index, shares[index]).length ? [index] : []))));
  const chosen: number[] = [];
  while ((open = open.filter((set) => set.size && !chosen.some((index) => set.has(index)))).length) {
    let best = -1;
    let count = 0;
    queries.forEach((_, index) => {
      const hits = open.filter((set) => set.has(index)).length;
      if (hits && hits >= count) { best = index; count = hits; }
    });
    chosen.push(best);
  }
  return chosen.sort((a, b) => a - b);
}

export interface TableMatch {
  query: number;
  /** Every column of the table is in the result, so the drawn result can take its place. */
  whole: boolean;
  /** The table has a percentage column that equals the derived shares. */
  share: boolean;
  /** Column titles the model wrote, by result column. */
  labels: Record<number, string>;
}

const clean = (cell: string) => cell.replace(/[*`]/g, '').trim();
const oneNumber = (cell: string) => {
  const token = /^[-−+]?[¥￥$]?\s*[-−]?\d[\d,]*(?:\.\d+)?\s*(?:万|亿|億|%|％)?\s*(?:元|人|笔|件|个|台)?$/.test(cell);
  const number = /\d[\d,]*(?:\.\d+)?/.exec(cell)?.[0];
  if (!token || !number) return null;
  const plain = number.replace(/,/g, '');
  const unit = /(万|亿|億|%|％)/.exec(cell)?.[1].replace('％', '%') ?? '';
  return { start: 0, end: 0, value: Number(plain), decimals: plain.split('.')[1]?.length ?? 0, digits: 4, unit };
};

/** Does a table in the answer repeat a query result, row for row? */
export function matchTable(cells: string[][], queries: QueryResult[]): TableMatch | null {
  const [header, ...body] = cells.map((row) => row.map(clean));
  if (!header || !body.length) return null;
  for (let index = queries.length - 1; index >= 0; index -= 1) {
    const query = queries[index];
    if (query.rows.length !== body.length) continue;
    const labels: Record<number, string> = {};
    let numbers = 0;
    let share = false;
    let whole = true;
    header.forEach((title, column) => {
      const values = body.map((row) => row[column] ?? '');
      const found = query.columns.findIndex((name, c) => !(c in labels) && values.every((value, r) => {
        const cell = query.rows[r][c];
        if (value === cell.trim()) return true;
        const token = query.kinds[c] === 'number' ? oneNumber(value) : null;
        return token !== null && matchesCell(token, cell, name);
      }));
      if (found >= 0) {
        labels[found] = title;
        if (query.kinds[found] === 'number') numbers += 1;
        return;
      }
      if (values.every((value, r) => value === String(r + 1))) return;
      const derived = values.every((value) => /[%％]$/.test(value)) && query.kinds.some((kind, c) => {
        const shares = kind === 'number' ? sharesOf(query, c) : null;
        return shares?.every((value, r) => { const token = oneNumber(values[r]); return token && same(token, value); });
      });
      if (derived) share = true;
      else whole = false;
    });
    if (numbers) return { query: index, whole: whole && query.kinds.every((_, c) => c in labels), share, labels };
  }
  return null;
}

/** Pipe tables in Markdown source, as rows of cell text without the separator row. */
export function markdownTables(text: string): string[][][] {
  const tables: string[][][] = [];
  const lines = text.replace(/```[\s\S]*?(?:```|$)/g, '').split('\n');
  const split = (line: string) => line.trim().replace(/^\||\|$/g, '').split("|").map((cell) => cell.trim());
  for (let i = 1; i < lines.length; i += 1) {
    if (!lines[i].includes('|') || !/^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[i]) || !lines[i - 1].includes('|')) continue;
    const rows = [split(lines[i - 1])];
    while (i + 1 < lines.length && lines[i + 1].includes('|')) rows.push(split(lines[i += 1]));
    tables.push(rows);
  }
  return tables;
}
