import { useState } from 'react';
import { useChatHost } from '../components/ChatHost';
import { formatSql, type QueryResult } from './queryResult';
import { shapeOf } from './resultShape';
import { PivotTable, ResultTable } from './ResultTable';

interface QueryDetailProps {
  query: QueryResult;
  labels?: string[];
  index?: number;
  active?: ReadonlySet<string>;
  /** Off when the same rows are already on screen as a table or bars. */
  showRows?: boolean;
}

/** SQL with the names of the highlighted result columns marked. */
function markedSql(sql: string, names: string[]) {
  const wanted = names.filter(Boolean).map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  if (!wanted.length) return sql;
  return sql.split(new RegExp(`(${wanted.join('|')})`)).map((part, i, parts) => {
    const whole = !/^\w/.test(part) || (!/\w$/.test(parts[i - 1] ?? '') && !/^\w/.test(parts[i + 1] ?? ''));
    return i % 2 && whole ? <mark key={i}>{part}</mark> : part;
  });
}

/** What a query returned and the SQL behind it. */
export function QueryDetail({ query, labels, index = 0, active, showRows = true }: QueryDetailProps) {
  const { localize, copyText } = useChatHost();
  const [copied, setCopied] = useState(false);
  const columns = [...new Set([...(active ?? [])].filter((key) => key.startsWith(`${index}:`))
    .map((key) => query.columns[Number(key.split('-')[1])]))];
  const shape = shapeOf(query);
  const pivot = shape.kind === 'lines' && shape.series.length > 1 ? shape : null;
  return (
    <div className="data-detail">
      {showRows && query.rows.length > 0 && (pivot
        ? <PivotTable query={query} shape={pivot} label={labels?.[pivot.x] ?? query.columns[pivot.x]} index={index} active={active} />
        : <ResultTable query={query} labels={labels} index={index} active={active} />)}
      {query.sql && <>
        <div className="data-detail-head">
          <span>{localize('shared:data_answer.sqlRows', { count: query.rows.length })}</span>
          <button type="button" onClick={() => {
            void copyText(query.sql);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1500);
          }}>{localize(copied ? 'shared:data_answer.copied' : 'shared:data_answer.copySql')}</button>
        </div>
        <pre className="scrollbar-os"><code>{markedSql(formatSql(query.sql), columns)}</code></pre>
      </>}
    </div>
  );
}
