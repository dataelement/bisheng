/**
 * F017: reads the text `query_data` returns (backend `data_source/domain/services/tools.py`).
 * Anything unexpected gives `null`, and the caller shows the answer without data features.
 */
export interface DataCall {
  sql: string;
  /** Raw tool output: a string, or `[{ text }]` as stored with daily chat messages. */
  output: unknown;
  display?: string;
  xColumn?: string;
  valueColumn?: string;
  seriesColumn?: string;
}

export type ColumnKind = 'number' | 'date' | 'text';

export interface QueryResult {
  sql: string;
  sourceName: string;
  columns: string[];
  kinds: ColumnKind[];
  rows: string[][];
  /** The row limit was reached, so totals and shares cannot be derived. */
  truncated: boolean;
  hint: { display: string; x: string; value: string; series: string };
}

const HEAD = /^返回 (\d+) 行(?:，来自数据源「(.*?)」)?。([^\n]*)第 2 行起为 CSV。\n/;
const NUMBER = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/;
const DATE = /^\d{4}(?:[-/.年]\s?\d{1,2}(?:月|[-/.月]\d{1,2}日?(?:[ T]\d{2}:\d{2}.*)?)?|[-\s年]?\s?(?:Q[1-4]|第?[一二三四1-4]季度))$/i;
// Digits that name something instead of measuring it.
const CODE_NAME = /(?:^|_)(?:id|no|code|phone|mobile|tel|zip)$|编号|编码|代码|单号|号码|电话|手机|[a-z]Id$/;
const PERIOD_NAME = /^(?:.*_)?(?:year|month|quarter|week|day|yr|ym)$|^(?:年|年份|年度|月|月份|季度|周|日)$/i;

export const isNumeric = (value: string) => NUMBER.test(value);

export function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (quoted) {
      if (char !== '"') cell += char;
      else if (text[i + 1] === '"') { cell += '"'; i += 1; }
      else quoted = false;
    } else if (char === '"') quoted = true;
    else if (char === ',') { row.push(cell); cell = ''; }
    else if (char === '\n') { row.push(cell); rows.push(row); row = []; cell = ''; }
    else cell += char;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

function outputText(output: unknown): string {
  if (Array.isArray(output)) return output.length === 1 ? outputText(output[0]) : '';
  if (output && typeof output === 'object') return outputText((output as { text?: unknown }).text);
  return typeof output === 'string' ? output : '';
}

function columnKind(name: string, values: string[]): ColumnKind {
  const filled = values.filter(Boolean);
  if (!filled.length) return 'text';
  if (filled.every((value) => DATE.test(value))) return 'date';
  if (!filled.every(isNumeric)) return 'text';
  if (CODE_NAME.test(name)) return 'text';
  return PERIOD_NAME.test(name) && filled.every((value) => /^\d{1,6}$/.test(value)) ? 'date' : 'number';
}

export function parseQueryResult(call: DataCall): QueryResult | null {
  const text = outputText(call.output);
  const head = HEAD.exec(text);
  if (!head) return null;
  const [columns, ...rows] = parseCsv(text.slice(head[0].length));
  // A different row count means the text was cut or stored elsewhere.
  if (!columns || rows.length !== Number(head[1]) || rows.some((row) => row.length !== columns.length)) return null;
  return {
    sql: call.sql,
    sourceName: head[2] ?? '',
    columns,
    kinds: columns.map((name, index) => columnKind(name, rows.map((row) => row[index]))),
    rows,
    truncated: /不完整/.test(head[3]),
    hint: {
      display: call.display ?? '', x: call.xColumn ?? '', value: call.valueColumn ?? '', series: call.seriesColumn ?? '',
    },
  };
}

/** The same query asked twice is one result; the later one counts. */
export function parseCalls(calls: DataCall[]): QueryResult[] {
  const byContent = new Map<string, QueryResult>();
  for (const call of calls) {
    const parsed = parseQueryResult(call);
    if (!parsed) continue;
    const key = JSON.stringify([parsed.columns, parsed.rows]);
    byContent.delete(key);
    byContent.set(key, parsed);
  }
  return [...byContent.values()];
}

const text = (value: unknown) => (typeof value === 'string' ? value : '');

/** One `query_data` call from its arguments and output, whichever chat recorded it. */
export function toDataCall(args: unknown, output: unknown): DataCall {
  let source: unknown = args;
  if (typeof args === 'string') {
    try { source = JSON.parse(args); } catch { source = {}; }
  }
  const record = (source && typeof source === 'object' ? source : {}) as Record<string, unknown>;
  return {
    sql: text(record.sql), output, display: text(record.display),
    xColumn: text(record.x_column), valueColumn: text(record.value_column), seriesColumn: text(record.series_column),
  };
}

/** Group digits without passing through a float, which would change long numbers. */
export function formatCell(value: string, kind: ColumnKind): string {
  if (kind === 'date') return value.replace(/[ T]00:00:00(?:\.0+)?$/, '');
  if (kind !== 'number' || !isNumeric(value) || /e/i.test(value)) return value;
  const [, sign, whole, fraction = ''] = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value) ?? ['', '', value];
  if (fraction.length > 2) {
    const small = Math.abs(Number(value)) < 1 && Number(value) !== 0;
    return Number(value).toLocaleString('en-US', small
      ? { maximumSignificantDigits: 3 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return `${sign}${whole.replace(/\B(?=(\d{3})+$)/g, ',')}${fraction ? `.${fraction}` : ''}`;
}

const CLAUSE = /^(?:select|from|where|group\s+by|having|order\s+by|limit|union(?:\s+all)?|(?:left|right|inner|full|cross)?\s*(?:outer\s+)?join)\b/i;

/** One-line SQL gets a line per top-level clause. SQL that already has lines is kept. */
export function formatSql(sql: string): string {
  if (sql.trim().includes('\n')) return sql.trim();
  let out = '';
  let depth = 0;
  let quote = '';
  for (let i = 0; i < sql.length; i += 1) {
    const char = sql[i];
    if (quote) { if (char === quote) quote = ''; }
    else if (char === "'" || char === '"' || char === '`') quote = char;
    else if (char === '(') depth += 1;
    else if (char === ')') depth -= 1;
    else if (depth === 0 && /\s/.test(char)) {
      const clause = CLAUSE.exec(sql.slice(i + 1));
      if (clause && out.trim()) { out = `${out.trimEnd()}\n${clause[0]}`; i += clause[0].length; continue; }
    }
    out += char;
  }
  return out.trim();
}
