// @ts-strict-ignore
"use client"

import { Skeleton, SkeletonGroup } from '@bisheng/ui'
import { queryChartData } from '@/controllers/API/dashboard'
import { ChartDataResponse, MetricDataResponse } from '@/pages/Dashboard/types/chartData'
import { ChartType, DashboardComponent } from '@/pages/Dashboard/types/dataConfig'
import { useEditorDashboardStore } from '@/store/dashboardStore'
import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BaseChart } from './BaseChart'
import { MetricCard } from './MetricCard'
import { useTranslation } from 'react-i18next'

interface ChartContainerProps {
  isDark: boolean;
  isPreviewMode: boolean;
  component: DashboardComponent;
}

export function ChartContainer({ isPreviewMode, isDark, component }: ChartContainerProps) {
  const { t } = useTranslation("dashboard")

  const chartRefreshTriggers = useEditorDashboardStore(state => state.chartRefreshTriggers)
  const currentDashboard = useEditorDashboardStore(state => state.currentDashboard)
  const refreshInfo = chartRefreshTriggers[component.id]
  const refreshTrigger = refreshInfo?.trigger || 0
  const queryParams = refreshInfo?.queryParams || []

  // Query chart data
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['chartData', component.id, refreshTrigger],
    queryFn: () => queryChartData({
      useId: isPreviewMode,
      dashboardId: currentDashboard?.id,
      component,
      queryParams
    }),
    // use refreshTrigger
    enabled: false // !!component.id && component.data_config.isConfigured
  });

  // Refetch when refresh trigger changes
  useEffect(() => {
    if (refreshTrigger > 0) {
      console.log('refreshInfo :>> ', component, refreshInfo);
      refetch()
    }
  }, [refreshTrigger, refetch])

  // A disabled query is already pending before its effect starts the manual fetch.
  if (refreshTrigger > 0 && isLoading) {
    return (
      <SkeletonGroup local label={t('updatingCharts')} className="flex size-full flex-col gap-4 overflow-hidden py-2">
        <Skeleton width="36%" height={14} />
        {component.type === ChartType.Metric ? (
          <Skeleton width="56%" height={32} />
        ) : (
          <div className="min-h-0 flex-1"><Skeleton width="100%" height="100%" radius={8} /></div>
        )}
      </SkeletonGroup>
    );
  }

  // No data
  // if (error || !component.data_config.isConfigured) {
  if (error || !component.data_config.isConfigured || !data) {
    return (
      <div className={`flex items-center justify-center h-full overflow-hidden relative ${component.type === ChartType.Metric && 'pt-4'}`}>
        {component.type === ChartType.Metric && <h3 className="absolute top-0 left-0 text-sm font-medium truncate dark:text-gray-400">
          <span className="no-drag cursor-pointer">{component.title}</span>
        </h3>}
        <img src={`${__APP_ENV__.BASE_URL}/assets/dashboard/ept-${component.type}.png`} className="max-w-60 max-h-full" />
        <div className='flex size-full absolute justify-center items-center'>
          <span className="text-sm bg-gray-50/80 px-2 py-1 text-primary truncate">{t(error ? 'operationFailed' : 'noDataInChart')}</span>
        </div>
      </div>
    );
  }

  // Render metric card
  if (component.type === 'metric') {
    return <MetricCard
      title={component.title}
      data={data as MetricDataResponse}
      dataConfig={component.data_config}
      isPreviewMode={isPreviewMode}
      styleConfig={component.style_config} />;
  }

  // Render chart
  return (
    <div className="relative h-full">
      <BaseChart
        isDark={isDark}
        data={data as ChartDataResponse}
        chartType={component.type}
        dataConfig={component.data_config}
        styleConfig={component.style_config}
      />
    </div>
  );
}
