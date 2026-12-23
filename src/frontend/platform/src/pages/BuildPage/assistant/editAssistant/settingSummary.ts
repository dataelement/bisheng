import type { SettingRowSummary } from '@/components/bs-comp/settingRow/SettingRow';
import type { AssistantDetail } from '@/types/assistant';

type Translate = (key: string, values?: Record<string, unknown>) => string;

function summarizeNames(names: string[], t: Translate): SettingRowSummary | null {
    if (!names.length) return null;
    if (names.length === 1) return { text: names[0] };
    return { text: names[0], suffix: t('build.summaryTotal', { total: names.length, rest: names.length - 1 }) };
}

export function summarizeParameters(assistant: AssistantDetail, t: Translate): SettingRowSummary {
    return { text: t('build.summaryParameters', { temperature: assistant.temperature ?? 1, maxToken: assistant.max_token ?? '' }) };
}

/** A knowledge base the current user cannot see arrives with an id only. */
export function knowledgeLabel(item: { id: number; name?: string }, t: Translate): string {
    return item.name || `${t('references.saved')}: ${item.id}`;
}

export function summarizeKnowledge(assistant: AssistantDetail, t: Translate) {
    return summarizeNames((assistant.knowledge_list ?? []).map(item => knowledgeLabel(item, t)), t);
}

export function summarizeTools(assistant: AssistantDetail, t: Translate) {
    return summarizeNames((assistant.tool_list ?? []).map(tool => tool.name), t);
}

export function summarizeSkills(assistant: AssistantDetail, t: Translate) {
    return summarizeNames((assistant.skill_bindings ?? []).map(skill => skill.name), t);
}

export function summarizeDataSource(assistant: AssistantDetail, t: Translate): SettingRowSummary | null {
    const binding = assistant.data_source_config;
    if (!binding) return null;
    return {
        text: binding.data_source_name || t('dataSource:app.unknownSource'),
        suffix: binding.table_ids ? t('build.summaryTables', { total: binding.table_ids.length }) : t('build.summaryAllTables'),
        divided: true,
    };
}

export function summarizeOpening(assistant: AssistantDetail, t: Translate): SettingRowSummary | null {
    const opening = (assistant.guide_word ?? '').split('\n').map(line => line.trim()).find(Boolean);
    const total = (assistant.guide_question ?? []).filter(question => question.trim()).length;
    const questions = total ? t('build.summaryQuestions', { total }) : undefined;
    if (!opening) return questions ? { text: questions } : null;
    return { text: opening, suffix: questions, divided: true };
}
