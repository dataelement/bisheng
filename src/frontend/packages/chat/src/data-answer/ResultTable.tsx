import { cn } from '@bisheng/ui';
import { formatCell, type QueryResult } from './queryResult';
import { cellKey, type ResultShape } from './resultShape';

interface ResultTableProps {
  query: QueryResult;
  labels?: string[];
  index?: number;
  active?: ReadonlySet<string>;
}

interface PivotTableProps {
  query: QueryResult;
  shape: Extract<ResultShape, { kind: 'lines' }>;
  label: string;
  index: number;
  active?: ReadonlySet<string>;
}

/** One row per period and one column per line, which is easier to check than a long list. */
export function PivotTable({ query, shape, label, index, active }: PivotTableProps) {
  return (
    <div className="data-table-frame scrollbar-os">
      <table className="data-table">
        <thead><tr>
          <th scope="col">{label}</th>
          {shape.series.map((line) => <th key={line.name} scope="col" className="text-right">{line.name}</th>)}
        </tr></thead>
        <tbody>
          {shape.ticks.map((tick, position) => (
            <tr key={tick}>
              <td>{formatCell(tick, 'date')}</td>
              {shape.series.map((line) => {
                const point = line.points.find((candidate) => candidate.x === position);
                const value = point && query.rows[point.row][point.column];
                const key = point && cellKey(index, point.row, point.column);
                return (
                  <td key={line.name} data-k={key} title={value} className={cn('text-right', key && active?.has(key) && 'is-on')}>
                    {value ? formatCell(value, 'number') : '–'}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Every row, inside a frame that scrolls: the header and the first column stay in view. */
export function ResultTable({ query, labels = query.columns, index = 0, active }: ResultTableProps) {
  return (
    <div className="data-table-frame scrollbar-os">
      <table className="data-table">
        <thead>
          <tr>{labels.map((label, column) => (
            <th key={column} scope="col" className={cn(query.kinds[column] === 'number' && 'text-right')}>{label}</th>
          ))}</tr>
        </thead>
        <tbody>
          {query.rows.map((row, r) => {
            const lit = !!active?.size && row.some((_, c) => active.has(cellKey(index, r, c)));
            return (
              <tr key={r} className={cn(lit && 'is-on')}>
                {row.map((value, c) => {
                  const key = cellKey(index, r, c);
                  return (
                    <td key={c} data-k={query.kinds[c] === 'number' ? key : undefined} title={value}
                      className={cn(query.kinds[c] === 'number' && 'text-right', active?.has(key) && 'is-on')}>
                      {formatCell(value, query.kinds[c])}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
