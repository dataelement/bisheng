import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';
import { useDataAnswer, type DrawnQuery } from './DataAnswerContext';
import { formatCell } from './queryResult';
import { cellKey, type ResultShape, type Series } from './resultShape';

type LinesShape = Extract<ResultShape, { kind: 'lines' }>;

/** Month names when every tick is a month of one year; otherwise the value as stored. */
function tickLabels(ticks: string[], language: string): string[] {
  const months = ticks.map((tick) => /^(\d{4})[-/.](\d{1,2})$/.exec(tick));
  if (months.every(Boolean) && new Set(months.map((month) => month?.[1])).size === 1) {
    const format = new Intl.DateTimeFormat(language, { month: 'short' });
    return months.map((month) => format.format(new Date(2000, Number(month?.[2]) - 1, 1)));
  }
  return ticks.map((tick) => formatCell(tick, 'date'));
}

/** Points worth a permanent label: the extremes, and the ends when there is a single line. */
function marked(series: Series, alone: boolean): Set<number> {
  const values = series.points.map((point) => point.value);
  const marks = new Set([values.indexOf(Math.max(...values)), values.indexOf(Math.min(...values))]);
  if (alone && values.length > 3) { marks.add(0); marks.add(values.length - 1); }
  return marks;
}

/** One emphasized line; the others stay grey and are named where they start, so no legend is needed. */
export function TrendChart({ item, shape }: { item: DrawnQuery; shape: LinesShape }) {
  const localize = useLocalize();
  const { i18n } = useTranslation();
  const { active } = useDataAnswer();
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [picked, setPicked] = useState(shape.series[0].name);
  const { series, ticks } = shape;
  const alone = series.length === 1;

  useLayoutEffect(() => {
    const element = frame.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const keyOf = (point: Series['points'][number]) => cellKey(item.index, point.row, point.column);
  // Pointing at a number in the answer brings its line forward.
  const pointed = series.find((line) => line.points.some((point) => active.has(keyOf(point))))?.name;
  const front = pointed ?? (series.some((line) => line.name === picked) ? picked : series[0].name);

  const labels = useMemo(() => tickLabels(ticks, i18n.language), [ticks, i18n.language]);
  const height = alone ? 220 : 260;
  const top = 30;
  const bottom = height - 34;
  const nameWidth = alone ? 0 : Math.min(96, 12 + Math.max(...series.map((line) =>
    [...line.name].reduce((sum, char) => sum + (char.charCodeAt(0) > 255 ? 12 : 7), 0))));
  const left = nameWidth + 8;
  const right = Math.max(left + 40, width - 8);
  const values = series.flatMap((line) => line.points.map((point) => point.value));
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const x = (tick: number) => left + ((right - left) * tick) / (ticks.length - 1);
  const y = (value: number) => bottom - ((bottom - top) * (value - low)) / (high - low || 1);
  const every = Math.max(1, Math.ceil((Math.max(...labels.map((label) => label.length)) * 8 + 16) / ((right - left) / (ticks.length - 1))));
  const anchor = (tick: number) => (tick === 0 ? 'start' : tick === ticks.length - 1 ? 'end' : 'middle');

  // Names start level with their line and move down when they would touch.
  const names = series.map((line) => ({ name: line.name, y: y(line.points[0].value) })).sort((a, b) => a.y - b.y);
  names.forEach((name, i) => { if (i) name.y = Math.max(name.y, names[i - 1].y + 18); });
  const over = names[names.length - 1].y - bottom;
  if (over > 0) names.forEach((name) => { name.y -= over; });

  const path = (line: Series) => line.points.map((point, i) =>
    `${i && line.points[i - 1].x === point.x - 1 ? 'L' : 'M'}${x(point.x)},${y(point.value)}`).join('');
  const ordered = [...series.filter((line) => line.name !== front), ...series.filter((line) => line.name === front)];

  return (
    <div ref={frame} className="data-trend">
      {shape.unit && <div className="data-caption"><span>{item.labels[item.query.columns.indexOf(shape.unit)]}</span></div>}
      {width > 0 && (
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="group"
          aria-label={localize('dataAnswer.trend', { name: series.map((line) => line.name).join(', ') })}>
          <line x1={left} x2={right} y1={y(0)} y2={y(0)} className="data-axis" />
          {labels.map((label, tick) => tick % every === 0 && (tick === 0 || right - x(tick) > 24 || tick === ticks.length - 1) && (
            <text key={tick} x={x(tick)} y={bottom + 22} textAnchor={anchor(tick)}>{label}</text>
          ))}
          {ordered.map((line) => {
            const isFront = line.name === front;
            const marks = isFront ? marked(line, alone) : new Set<number>();
            return (
              <g key={line.name}>
                <path d={path(line)} pathLength={1} className={cn('data-line', isFront && 'is-front')} />
                {line.points.map((point, i) => {
                  const on = active.has(keyOf(point));
                  const before = line.points[i - 1]?.value ?? Infinity;
                  const after = line.points[i + 1]?.value ?? Infinity;
                  const below = i > 0 && point.value < before && point.value <= after && y(point.value) + 26 < height - 12;
                  return (
                    <g key={i} data-k={keyOf(point)} className={cn('data-point', on && 'is-on')}>
                      <circle cx={x(point.x)} cy={y(point.value)} r={13} fill="transparent" />
                      <circle data-target cx={x(point.x)} cy={y(point.value)} r={on ? 5 : marks.has(i) ? 3.5 : 0} className="data-dot" />
                      {(on || marks.has(i)) && (
                        <text x={x(point.x)} y={y(point.value) + (below ? 20 : -12)} textAnchor={anchor(point.x)} className="data-point-value">
                          {formatCell(item.query.rows[point.row][point.column], 'number')}
                        </text>
                      )}
                    </g>
                  );
                })}
              </g>
            );
          })}
          {!alone && names.map((name) => (
            <text key={name.name} x={0} y={name.y + 4} role="button" tabIndex={0} aria-pressed={name.name === front}
              className={cn('data-series-name', name.name === front && 'is-front')}
              onPointerEnter={() => setPicked(name.name)} onFocus={() => setPicked(name.name)} onClick={() => setPicked(name.name)}>
              {[...name.name].length > 7 ? `${[...name.name].slice(0, 6).join('')}…` : name.name}<title>{name.name}</title>
            </text>
          ))}
        </svg>
      )}
    </div>
  );
}
