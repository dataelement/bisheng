import { isNumeric, type QueryResult } from './queryResult';

/** `row-column`; in a share chart the column after the last one is the computed percentage. */
export const cellKey = (query: number, row: number, column: number) => `${query}:${row}-${column}`;

export interface SeriesPoint { x: number; value: number; row: number; column: number }
export interface Series { name: string; points: SeriesPoint[] }

export type ResultShape =
  | { kind: 'none' | 'table' | 'figures' }
  | { kind: 'bars'; x: number; y: number }
  | { kind: 'share'; x: number; y: number; shares: number[] }
  | { kind: 'lines'; x: number; ticks: string[]; series: Series[]; unit: string };

const MAX_BARS = 20;
const MAX_SHARES = 12;
const MAX_SERIES = 8;

const unique = (values: string[]) => new Set(values).size === values.length;

/** Percentages the page derives itself, or null when the parts do not make a whole. */
export function sharesOf(query: QueryResult, column: number): number[] | null {
  if (query.truncated || query.rows.length < 2 || query.rows.length > MAX_SHARES) return null;
  const values = query.rows.map((row) => (isNumeric(row[column]) ? Number(row[column]) : NaN));
  const total = values.reduce((sum, value) => sum + value, 0);
  if (!values.every((value) => value >= 0) || !(total > 0)) return null;
  return values.map((value) => (value / total) * 100);
}

function byPeriod(a: string, b: string) {
  return isNumeric(a) && isNumeric(b) ? Number(a) - Number(b) : a.localeCompare(b, 'en', { numeric: true });
}

function linesOf(query: QueryResult, x: number, values: number[], by: number): ResultShape | null {
  const ticks = [...new Set(query.rows.map((row) => row[x]))].sort(byPeriod);
  if (ticks.length < 2 || ticks.includes('')) return null;
  const position = new Map(ticks.map((tick, index) => [tick, index]));
  const groups = new Map<string, SeriesPoint[]>();
  const seen = new Set<string>();
  for (const [row, cells] of query.rows.entries()) {
    for (const column of values) {
      const name = by >= 0 ? cells[by] : query.columns[column];
      const slot = JSON.stringify([name, cells[x]]);
      // Two values for one point: some other column splits the rows, so a line would be wrong.
      if (seen.has(slot)) return null;
      seen.add(slot);
      const points = groups.get(name) ?? [];
      groups.set(name, points);
      if (isNumeric(cells[column])) points.push({ x: position.get(cells[x]) ?? 0, value: Number(cells[column]), row, column });
    }
  }
  const total = (series: Series) => series.points.reduce((sum, point) => sum + Math.abs(point.value), 0);
  const series = [...groups].map(([name, points]) => ({ name, points: points.sort((a, b) => a.x - b.x) }))
    .filter((item) => item.points.length).sort((a, b) => total(b) - total(a));
  if (!series.length || series.length > MAX_SERIES) return null;
  return { kind: 'lines', x, ticks, series, unit: values.length === 1 ? query.columns[values[0]] : '' };
}

/** Values of very different size on one axis flatten the smaller line. */
function comparable(query: QueryResult, columns: number[]): boolean {
  const peaks = columns.map((column) => Math.max(...query.rows.map((row) => Math.abs(Number(row[column]) || 0))));
  return Math.max(...peaks) <= Math.min(...peaks) * 20;
}

/** The model's hint is used only when the data supports it; otherwise the data decides. */
export function shapeOf(query: QueryResult, wantsShare = false): ResultShape {
  const { rows, columns, kinds, hint } = query;
  if (!rows.length) return { kind: 'none' };
  const find = (name: string) => columns.findIndex((column) => column.toLowerCase() === name.trim().toLowerCase());
  const numbers = columns.map((_, index) => index).filter((index) => kinds[index] === 'number');
  const dates = columns.map((_, index) => index).filter((index) => kinds[index] === 'date');
  const texts = columns.map((_, index) => index).filter((index) => kinds[index] === 'text');
  const hintedValue = find(hint.value);
  const y = kinds[hintedValue] === 'number' ? hintedValue : numbers[0] ?? -1;
  const hintedX = find(hint.x);
  const x = hintedX >= 0 && hintedX !== y ? hintedX : columns.findIndex((_, index) => kinds[index] !== 'number');
  const display = wantsShare ? 'share' : hint.display.trim().toLowerCase();
  const named = x >= 0 && y >= 0 && rows.length >= 2 && unique(rows.map((row) => row[x]));

  if (display === 'table') return { kind: 'table' };
  if (display === 'share' && named) {
    const shares = sharesOf(query, y);
    if (shares) return { kind: 'share', x, y, shares };
  }
  if (display === 'bars' && named && rows.length <= MAX_BARS) return { kind: 'bars', x, y };
  if ((display === 'line' || display === 'lines') && x >= 0 && y >= 0 && kinds[x] === 'date') {
    const hintedSeries = find(hint.series);
    const by = kinds[hintedSeries] === 'text' ? hintedSeries : display === 'lines' && texts.length === 1 ? texts[0] : -1;
    const lines = linesOf(query, x, [y], by);
    if (lines) return lines;
  }

  if (rows.length === 1) return numbers.length === columns.length && columns.length <= 4 ? { kind: 'figures' } : { kind: 'table' };
  if (dates.length === 1 && rows.length >= 3) {
    const wide = !texts.length && numbers.length >= 1 && numbers.length <= 3 && comparable(query, numbers);
    const long = texts.length === 1 && numbers.length === 1;
    const lines = wide ? linesOf(query, dates[0], numbers, -1) : long ? linesOf(query, dates[0], numbers, texts[0]) : null;
    if (lines) return lines;
  }
  if (columns.length === 2 && numbers.length === 1 && named && rows.length <= MAX_BARS) return { kind: 'bars', x, y };
  return { kind: 'table' };
}
