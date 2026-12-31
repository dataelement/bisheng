import { Button } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Area,
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/bs-ui/popover';
import type { UsageAnalytics } from '@/controllers/API/dshUsageAnalytics';
import { formatUsageAmount, metricKeys, usageScale, type Metric } from './usagePresentation';

const brand = 'rgb(var(--brand-500))';
const secondary = 'var(--usage-series-relative)';
const chartTicks = { fontSize: 11, fill: 'rgb(var(--text-3))' };
const chartGroups = [
  { title: 'tokens', scale: 'tokenPerDay', metrics: ['tokens'] },
  { title: 'rounds', scale: 'roundsPerDay', metrics: ['rounds'] },
  {
    title: 'runtime',
    scale: 'runtimePerDay',
    metrics: ['absolute', 'relative'],
  },
] as const;

type MetricTitle = (typeof chartGroups)[number]['title'];
type DefinitionTrigger = 'hover' | 'press';

interface MetricDefinitionProps {
  metric: MetricTitle;
  trigger: DefinitionTrigger | null;
  onChange: (trigger: DefinitionTrigger | null) => void;
}

function MetricDefinition({ metric, trigger, onChange }: MetricDefinitionProps) {
  const { t } = useTranslation('usageAnalysis');
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const openedBy = useRef<DefinitionTrigger>('hover');
  const content = useRef<HTMLDivElement>(null);
  const label = t('metricDefinitionLabel', { metric: t(metric) });

  useEffect(() => () => clearTimeout(timer.current), []);

  const handleChange = (next: DefinitionTrigger | null) => {
    clearTimeout(timer.current);
    if (next) openedBy.current = next;
    onChange(next);
  };
  const handleHoverLeave = () => {
    clearTimeout(timer.current);
    if (trigger === 'hover') {
      timer.current = setTimeout(() => onChange(null), 150);
    }
  };

  return (
    <Popover
      open={trigger !== null}
      onOpenChange={(open) => handleChange(open ? 'press' : null)}
    >
      <PopoverTrigger asChild>
        <Button
          variant="text"
          size="small"
          className="usage-metric-help"
          aria-label={label}
          onPointerEnter={(event) => {
            clearTimeout(timer.current);
            if (event.pointerType === 'mouse' && !trigger) {
              timer.current = setTimeout(() => handleChange('hover'), 100);
            }
          }}
          onPointerLeave={handleHoverLeave}
          onClick={(event) => {
            if (trigger === 'hover') {
              event.preventDefault();
              handleChange('press');
              content.current?.focus();
            }
          }}
        >
          {t(metric)}
          <Outlined.Question className="usage-metric-help-icon" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        ref={content}
        align="start"
        side="top"
        sideOffset={4}
        collisionPadding={12}
        className="usage-metric-definition"
        aria-label={label}
        onPointerEnter={() => clearTimeout(timer.current)}
        onPointerLeave={handleHoverLeave}
        onOpenAutoFocus={(event) => {
          if (openedBy.current === 'hover') event.preventDefault();
        }}
        onCloseAutoFocus={(event) => {
          if (openedBy.current === 'hover') event.preventDefault();
        }}
      >
        <h4>{label}</h4>
        <p>{t(`metricDefinition.${metric}.first`)}</p>
        <p>{t(`metricDefinition.${metric}.second`)}</p>
        {metric === 'runtime' && (
          <p className="usage-metric-definition-example">
            {t('metricDefinition.runtime.example')}
          </p>
        )}
      </PopoverContent>
    </Popover>
  );
}

function chartValue(value: number | null | undefined, divisor: number) {
  return value == null ? null : value / divisor;
}
function dateLabel(date: string) {
  return date?.slice(5).replace('-', '/') ?? '—';
}

export function MetricOverview({ data }: { data: UsageAnalytics }) {
  const { t, i18n } = useTranslation('usageAnalysis');
  const [definition, setDefinition] = useState<{
    metric: MetricTitle;
    trigger: DefinitionTrigger;
  } | null>(null);
  const dates = data.buckets.map(({ start_at }) => start_at.slice(0, 10));
  const scales = {
    tokens: usageScale(Math.max(0, ...data.buckets.map(({ metrics }) => metrics.tokens?.value ?? 0)), 'tokens'),
    rounds: usageScale(0, 'rounds'),
    runtime: usageScale(Math.max(0, ...data.buckets.flatMap(({ metrics }) => [
      metrics.absolute_active_seconds?.value ?? 0, metrics.relative_active_seconds?.value ?? 0,
    ])), 'absolute'),
  };
  const series = data.buckets.map(({ start_at, metrics }) => ({
    date: start_at.slice(0, 10),
    tokens: chartValue(metrics.tokens?.value, scales.tokens.divisor),
    rounds: metrics.active_submissions?.value ?? null,
    absolute: chartValue(metrics.absolute_active_seconds?.value, scales.runtime.divisor),
    relative: chartValue(metrics.relative_active_seconds?.value, scales.runtime.divisor),
  }));
  const ticks = [
    ...new Set([
      dates[0],
      dates[Math.floor((dates.length - 1) / 2)],
      dates[dates.length - 1],
    ]),
  ];
  const label = (metric: Metric) =>
    metric === 'absolute' || metric === 'relative'
      ? t(`${metric}Legend`)
      : t(metric);
  const trendLabel = (title: MetricTitle, scale: (typeof chartGroups)[number]['scale']) =>
    title === 'rounds' ? t('live.dailySubmissions') : t(scale, { unit: t(scales[title].unit) });

  return (
    <section className="usage-overview">
      <div className="usage-overview-head">
        <h3>{t('overview')}</h3>
        <span className="usage-muted">
          {dateLabel(dates[0])}
          {dates.length > 1 && ` – ${dateLabel(dates[dates.length - 1])}`}
          {' · '}
          {t(Object.values(data.previous?.changes ?? {}).some((change) => change.rate != null) ? 'vsPrevious' : 'noPeriodCoverage')}
        </span>
      </div>
      <div className="usage-metrics">
        {chartGroups.map(({ title, scale, metrics }) => (
          <section
            key={title}
            className={`usage-card ${title === 'runtime' ? 'usage-runtime-card' : ''}`}
            aria-label={t(title)}
          >
            <h3 className="usage-metric-heading">
              <MetricDefinition
                metric={title}
                trigger={definition?.metric === title ? definition.trigger : null}
                onChange={(trigger) => {
                  setDefinition((current) => {
                    if (trigger) return { metric: title, trigger };
                    return current?.metric === title ? null : current;
                  });
                }}
              />
            </h3>
            <div className="usage-metric-pair">
              {metrics.map((metric) => {
                const value = data.totals[metricKeys[metric]];
                const display = value?.value == null ? null : formatUsageAmount(value.value, metric, i18n.resolvedLanguage);
                const change = data.previous?.changes[metricKeys[metric]];
                const rate = change?.rate;
                const delta = rate == null ? null : 100 * rate;
                const unavailableChange = change?.reasons?.includes('previous_zero') ? t('noBase') : null;
                return (
                  <div
                    className="usage-metric-value"
                    key={metric}
                    data-metric={metric}
                  >
                    {title === 'runtime' && (
                      <span className="usage-runtime-legend">
                        <i data-series={metric} aria-hidden="true" />{' '}
                        {label(metric)}
                      </span>
                    )}
                    <strong>{display?.amount ?? '—'}</strong>
                    {display && <small>{t(display.unit)}</small>}
                    <span className="usage-change">
                      {value?.availability === 'partial' ? t('live.partial') :
                        value?.availability !== 'complete' ? t('live.unavailable') :
                        delta == null ? unavailableChange : `${delta > 0 ? '↑ ' : delta < 0 ? '↓ ' : ''}${Math.abs(delta).toFixed(1)}%`}
                    </span>
                  </div>
                );
              })}
            </div>
            <span className="usage-muted">{trendLabel(title, scale)}</span>
            <div
              className="usage-chart"
              role="img"
              aria-label={trendLabel(title, scale)}
            >
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <ComposedChart
                  data={series}
                  margin={{ top: 8, right: 9, bottom: 0, left: 0 }}
                >
                  <CartesianGrid
                    vertical={false}
                    stroke="rgb(var(--border-base))"
                  />
                  <XAxis
                    dataKey="date"
                    ticks={ticks}
                    interval={0}
                    tickFormatter={dateLabel}
                    axisLine={false}
                    tickLine={false}
                    tick={chartTicks}
                    padding={
                      title === 'rounds' ? undefined : { left: 14, right: 14 }
                    }
                  />
                  <YAxis
                    width={title === 'tokens' && scales.tokens.divisor === 1 ? 60 : 38}
                    tickCount={3}
                    domain={[0, 'auto']}
                    allowDecimals={title !== 'rounds'}
                    axisLine={false}
                    tickLine={false}
                    tick={chartTicks}
                  />
                  <Tooltip
                    labelFormatter={(date) => dateLabel(String(date))}
                    formatter={(value: number, key: Metric) => {
                      const { amount, unit } = formatUsageAmount(value * scales[title].divisor, key, i18n.resolvedLanguage);
                      return [`${amount} ${t(unit)}`, label(key)];
                    }}
                    wrapperClassName="usage-chart-tooltip"
                  />
                  {title === 'tokens' && (
                    <Area
                      dataKey="tokens"
                      stroke={brand}
                      fill={brand}
                      fillOpacity={0.1}
                      strokeWidth={2}
                      dot={dates.length === 1}
                      isAnimationActive={false}
                    />
                  )}
                  {title === 'rounds' && (
                    <Bar
                      dataKey="rounds"
                      fill={brand}
                      fillOpacity={0.75}
                      maxBarSize={23}
                      radius={[3, 3, 0, 0]}
                      isAnimationActive={false}
                    />
                  )}
                  {title === 'runtime' && (
                    <>
                      <Line
                        dataKey="absolute"
                        stroke={brand}
                        strokeWidth={2.2}
                        dot={dates.length === 1}
                        isAnimationActive={false}
                      />
                      <Line
                        dataKey="relative"
                        stroke={secondary}
                        strokeWidth={2.2}
                        strokeDasharray="4 4"
                        dot={dates.length === 1}
                        isAnimationActive={false}
                      />
                    </>
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </section>
        ))}
      </div>
    </section>
  );
}
