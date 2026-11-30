import { asRecord } from '@bisheng/chat/core';
import type { BusinessRecord, RecapNode, RecapStatus } from './recapProtocol';
import type { BusinessAdvisorScene } from './scenes';

type Copy = (key: string, options?: Record<string, unknown>) => string;
const count = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const waiting = new Set(['needs_clarification', 'needs_input', 'needs_query', 'needs_new_query', 'needs_new_api_files', 'invalid_selection', 'no_exact_match']);
const failed = new Set(['initialization_error', 'execution_error', 'source_unavailable', 'state_error', 'state_integrity_error', 'state_budget_exceeded',
  'invalid_request', 'import_error', 'api_error', 'api_failure', 'engine_failed', 'engine_unavailable', 'engine_invalid_response', 'stale_reference']);

/** Project the two registered tools' terminal JSON receipts onto the original recap vocabulary. */
/* eslint-disable no-restricted-syntax -- titles are fixed identifiers in the legacy recap protocol. */
export function nativeAdvisorReceipt(value: Record<string, unknown>, scene: BusinessAdvisorScene, tool: string, t: Copy): BusinessRecord | null {
  const recognized = scene === 'procurement' && tool === 'procurement_execute' && value.protocol === 'procurement-native-bridge-v1'
    || scene === 'customs' && tool === 'customs_execute' && value.protocol === 'customs-fixed-entry-v1';
  if (!recognized || value.terminal !== true || value.next_action !== 'none' || typeof value.outcome !== 'string') return null;

  const c: Copy = (key, options) => t(`zhgyl.flowCopy.${key}`, options);
  const nodes: RecapNode[] = [];
  const add = (title: string, summary: string, status: RecapStatus = 'done', details: string[] = []) => nodes.push({ title, summary, status, details });
  add('理解本轮需求', c('scopeProcessed', { scene: c(scene) }));

  if (failed.has(value.outcome)) add('本轮处理未完成', c('resultFailed'), 'error');
  else if (value.status === 'user_clarification' || waiting.has(value.outcome)) add('核对必要条件', c('inputRequested'), 'waiting');
  else if (scene === 'procurement') {
    if (['ok', 'no_records', 'partial'].includes(value.outcome) && Array.isArray(value.models)) {
      for (const item of value.models.slice(0, 3)) {
        const model = asRecord(item);
        const counts = asRecord(model.counts);
        if (typeof model.model !== 'string' || !count(counts.total_matches) || !count(counts.original_batch_records)) continue;
        add('核对历史与筛选', c('nativeProcurementCounts', { model: model.model.slice(0, 100), original: counts.original_batch_records, matched: counts.total_matches }),
          counts.total_matches ? 'done' : 'empty');
        const groups = asRecord(model.supplier_counts);
        const buyer = String(model.purchaser || '').toLowerCase();
        const list = ['空客', '空中客车', 'airbus'].includes(buyer) ? 'QPL' : ['商飞', '中国商飞', 'comac'].includes(buyer) ? 'QSL' : '';
        if (model.view === 'suppliers' && list && count(groups.historical_supplier_groups) && groups.historical_supplier_groups > 0 && count(groups.total_items) && count(groups.excluded_supplier_groups)) {
          add(`按甲方核验 ${list}`, c('nativeQualificationCounts', { groups: groups.historical_supplier_groups, included: groups.total_items, excluded: groups.excluded_supplier_groups }));
        }
      }
      if (nodes.length > 1) add('形成本轮结果', c('resultReturned'));
    }
    if (['confirmed', 'already_confirmed', 'unconfirmed'].includes(value.outcome)) add('更新本对话确认记录', c('executeComplete'));
  } else if (value.outcome === 'capability_limits') add('核对数据边界', c('replyScope'));
  else if (['ok', 'no_records', 'recommended'].includes(value.outcome)) {
    const counts = asRecord(value.counts);
    const match = asRecord(value.match);
    if (count(counts.matched_details) && count(counts.unique_bills)) {
      const empty = value.outcome === 'no_records' || counts.matched_details === 0;
      const status = empty ? 'empty' : 'done';
      const label = match.match_type === 'full' ? 'nativeFullMatch' : match.match_type === 'approximate' ? 'nativeApproximateMatch' : 'nativeHistoricalMatch';
      add('核对查询与匹配', c(empty ? 'noMatch' : label), status, ['保护条件：目的港、危化属性；重量采用毛重口径']);
      if (value.reference_strength === 'protected_only') add('核对参考强度', c('nativeWeakMatch'));
      add('核对费用与完整覆盖', c('nativeFeeCoverage', { rows: counts.matched_details, bills: counts.unique_bills }), status, ['共享账单按完整覆盖展示，总额去重，不自动分摊']);
      if (Array.isArray(value.recommendation) && value.recommendation.length) add('整理报关代理候选', c('nativeCandidateCount', { count: value.recommendation.length }));
      add('展示历史参考', c(empty ? 'noMatch' : 'resultReturned'), status);
    }
  }
  return nodes.length > 1 ? { version: 1, mode: 'execution_recap', scene, nodes } : null;
}
