import { useTranslation } from 'react-i18next';
import { formatUsageAmount, number, type Metric } from './usagePresentation';

export type AggregateMetrics = Partial<Record<Metric, number>>;

export interface ComparisonSort {
  metric: Metric;
  descending: boolean;
}

interface ComparisonMetricHeadingsProps {
  perPerson?: boolean;
  sort: ComparisonSort;
  onSort: (metric: Metric) => void;
}

export function ComparisonMetricHeadings({
  perPerson = false,
  sort,
  onSort,
}: ComparisonMetricHeadingsProps) {
  const { t } = useTranslation('usageAnalysis');
  const basis = perPerson ? t('perPerson') : '';
  const direction = sort.descending ? 'descending' : 'ascending';
  const sortHeader = (metric: Metric, label: string, metricName = label) => (
    <button
      className="usage-compare-sort"
      type="button"
      aria-label={t('sortByMetric', { metric: metricName })}
      aria-pressed={sort.metric === metric}
      onClick={() => onSort(metric)}
    >
      {label}
      {sort.metric === metric && (
        <span aria-hidden="true"> {sort.descending ? '↓' : '↑'}</span>
      )}
    </button>
  );
  return (
    <>
      <th
        scope="col"
        aria-sort={sort.metric === 'tokens' ? direction : undefined}
      >
        {sortHeader('tokens', 'Token')}
        {basis && <small>{basis}</small>}
      </th>
      <th
        scope="col"
        aria-sort={sort.metric === 'rounds' ? direction : undefined}
      >
        <div className="usage-compare-rounds-block">
          {sortHeader('rounds', t('roundsShort'))}
          <small>
            {t('unitRound')}
            {perPerson && t('perPersonUnit')}
          </small>
        </div>
      </th>
      <th
        scope="col"
        aria-sort={
          sort.metric === 'relative' || sort.metric === 'absolute'
            ? direction
            : undefined
        }
      >
        <div className="usage-compare-time-block">
          {t('compareRuntime')}
          {basis && <span className="usage-compare-unit">{basis}</span>}
          <div className="usage-compare-time-sort">
            {sortHeader(
              'relative',
              t('compareRelativeLabel'),
              t('relativeShort'),
            )}
            {sortHeader(
              'absolute',
              t('compareAbsoluteLabel'),
              t('absoluteShort'),
            )}
          </div>
        </div>
      </th>
    </>
  );
}

interface ComparisonMetricCellsProps {
  values: AggregateMetrics;
  roundScale: number;
  timeScale: number;
  perPerson?: boolean;
  partial?: Set<Metric>;
}

export function ComparisonMetricCells({
  values,
  roundScale,
  timeScale,
  perPerson = false,
  partial,
}: ComparisonMetricCellsProps) {
  const { t, i18n } = useTranslation('usageAnalysis');
  const { tokens, rounds, absolute, relative } = values;
  const marked = (metric: Metric) => partial?.has(metric)
    ? <sup title={t('live.partial')}>*</sup>
    : null;
  const display = (metric: Metric) => {
    const value = values[metric];
    if (value === undefined) return '—';
    const { amount, unit } = formatUsageAmount(value, metric, i18n.resolvedLanguage, perPerson);
    return metric === 'rounds' ? amount : `${amount} ${t(unit)}`;
  };
  return (
    <>
      <td data-metric="tokens">
        <strong
          title={tokens === undefined ? undefined : `${number(tokens)} Token`}
        >
          {display('tokens')}{marked('tokens')}
        </strong>
      </td>
      <td data-metric="rounds">
        <div className="usage-compare-rounds-block usage-compare-rounds-line">
          <strong>{display('rounds')}{marked('rounds')}</strong>
          {rounds !== undefined && (
            <div className="usage-compare-track" aria-hidden="true">
              <span
                className="usage-compare-rounds"
                style={{ width: `${(100 * rounds) / roundScale}%` }}
              />
            </div>
          )}
        </div>
      </td>
      <td>
        <div className="usage-compare-time-block">
          <div className="usage-compare-time-values">
            <span>
              <small>{t('compareRelativeLabel')}</small>
              <strong data-metric="relative">{display('relative')}{marked('relative')}</strong>
            </span>
            <span>
              <small>{t('compareAbsoluteLabel')}</small>
              <strong data-metric="absolute">{display('absolute')}{marked('absolute')}</strong>
            </span>
          </div>
          {absolute !== undefined && relative !== undefined && (
            <div className="usage-compare-track" aria-hidden="true">
              <span
                className="usage-compare-total-time"
                style={{ width: `${(100 * absolute) / timeScale}%` }}
              >
                <span
                  className="usage-compare-relative"
                  style={{
                    width: `${absolute ? (100 * relative) / absolute : 0}%`,
                  }}
                />
              </span>
            </div>
          )}
        </div>
      </td>
    </>
  );
}

export function ComparisonLegend() {
  const { t } = useTranslation('usageAnalysis');
  return (
    <div className="usage-compare-legend">
      <span className="usage-compare-scale">{t('compareTableScale')}</span>
      <span>
        <i className="usage-compare-relative" aria-hidden="true" />
        {t('relativeShort')}
      </span>
      <span>
        <i className="usage-compare-total-time" aria-hidden="true" />
        {t('compareParallelOverlap')}
      </span>
    </div>
  );
}
