import type { CSSProperties } from 'react';
import { useChatHost } from '../components/ChatHost';
import { cn } from '@bisheng/ui';
import { useDataAnswer, type DrawnQuery } from './DataAnswerContext';
import { formatCell, isNumeric } from './queryResult';
import { cellKey } from './resultShape';
import { ResultTable } from './ResultTable';
import { TrendChart } from './TrendChart';

const vars = (values: Record<string, string | number>) => values as CSSProperties;

/** Each value as a line as long as it is large: a table row and a bar at once. */
function Bars({ item, x, y }: { item: DrawnQuery; x: number; y: number }) {
  const { active } = useDataAnswer();
  const { query, labels, index } = item;
  const values = query.rows.map((row) => (isNumeric(row[y]) ? Number(row[y]) : 0));
  const low = Math.min(0, ...values);
  const span = Math.max(0, ...values) - low || 1;
  const zero = (-low / span) * 100;
  return <>
    <div className="data-caption"><span>{labels[x]}</span><span>{labels[y]}</span></div>
    {query.rows.map((row, r) => {
      const key = cellKey(index, r, y);
      const length = (Math.abs(values[r]) / span) * 100;
      return (
        <div key={r} data-k={key} className={cn('data-row', active.has(key) && 'is-on')}>
          <span className="data-name">{row[x] || '–'}</span>
          <span data-target className="data-value" title={row[y]}>{formatCell(row[y], 'number') || '–'}</span>
          <div className={cn('data-bar', low < 0 && 'has-zero')} style={vars({ '--zero': `${zero}%` })}>
            <i style={vars({
              '--i': r, '--origin': values[r] < 0 ? '100%' : '0',
              left: `${values[r] < 0 ? zero - length : zero}%`, width: `${length}%`,
            })} />
          </div>
        </div>
      );
    })}
  </>;
}

function Share({ item, x, y, shares }: { item: DrawnQuery; x: number; y: number; shares: number[] }) {
  const { active } = useDataAnswer();
  const { localize } = useChatHost();
  const { query, labels, index } = item;
  const order = shares.map((_, r) => r).sort((a, b) => shares[b] - shares[a]);
  const tone = (rank: number) => `${Math.max(14, 100 - rank * 20)}%`;
  const isOn = (r: number) => active.has(cellKey(index, r, y)) || active.has(cellKey(index, r, query.columns.length));
  return <>
    <div className="data-caption data-share">
      <span /><span>{labels[x]}</span><span>{localize('shared:data_answer.share')}</span><span>{labels[y]}</span>
    </div>
    <div className="data-strip" aria-hidden="true">
      {order.map((r, rank) => shares[r] > 0 && (
        <i key={r} data-k={cellKey(index, r, y)} className={cn(isOn(r) && 'is-on')}
          style={vars({ flexGrow: shares[r], '--i': rank, '--tone': tone(rank) })} />
      ))}
    </div>
    {order.map((r, rank) => {
      const shareKey = cellKey(index, r, query.columns.length);
      return (
        <div key={r} data-k={cellKey(index, r, y)} className={cn('data-share data-share-row', isOn(r) && 'is-on')}>
          <i style={vars({ '--tone': tone(rank) })} />
          <span className="data-name">{query.rows[r][x] || '–'}</span>
          <span data-k={shareKey} data-target data-under className={cn('data-value', active.has(shareKey) && 'is-on')}>
            {shares[r].toFixed(1)}%
          </span>
          <span data-target className="data-amount" title={query.rows[r][y]}>{formatCell(query.rows[r][y], 'number')}</span>
        </div>
      );
    })}
  </>;
}

function Figures({ item }: { item: DrawnQuery }) {
  const { active } = useDataAnswer();
  return (
    <div className="data-figures">
      {item.query.rows[0].map((value, c) => {
        const key = cellKey(item.index, 0, c);
        return (
          <div key={c} data-k={key} data-target data-under className={cn('data-figure', active.has(key) && 'is-on')}>
            <strong title={value}>{formatCell(value, 'number')}</strong><span>{item.labels[c]}</span>
          </div>
        );
      })}
    </div>
  );
}

/** One query result, drawn by its shape. */
export function ResultView({ index }: { index: number }) {
  const { drawn, active, animate } = useDataAnswer();
  const item = drawn.find((candidate) => candidate.index === index);
  if (!item || item.shape.kind === 'none') return null;
  const { shape } = item;
  const lit = [...active].some((key) => key.startsWith(`${index}:`));
  return (
    <div data-testid="data-result" data-shape={shape.kind} className={cn('data-result', lit && 'is-lit', animate && 'is-new')}>
      {shape.kind === 'bars' && <Bars item={item} x={shape.x} y={shape.y} />}
      {shape.kind === 'share' && <Share item={item} x={shape.x} y={shape.y} shares={shape.shares} />}
      {shape.kind === 'figures' && <Figures item={item} />}
      {shape.kind === 'lines' && <TrendChart item={item} shape={shape} />}
      {shape.kind === 'table' && <ResultTable query={item.query} labels={item.labels} index={index} active={active} />}
    </div>
  );
}

/** Element the Markdown plugin leaves where the answer repeated a result as a table. */
export function InlineResult(props: { 'data-query'?: string }) {
  return <ResultView index={Number(props['data-query'])} />;
}
