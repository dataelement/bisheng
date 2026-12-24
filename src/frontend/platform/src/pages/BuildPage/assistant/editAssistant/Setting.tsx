import { DataSourceField } from '@/components/bs-comp/dataSource/DataSourceField';
import { AssistantSkillSelect } from '@/components/bs-comp/formFields/AssistantSkillSelect';
import { SettingGroup, SettingRow, settingRowId } from '@/components/bs-comp/settingRow/SettingRow';
import { Accordion } from '@/components/bs-ui/accordion';
import AssistantSetting from '@/components/Pro/security/AssistantSetting';
import { locationContext } from '@/contexts/locationContext';
import { useAssistantStore } from '@/store/assistantStore';
import { Switch } from '@bisheng/ui';
import { useContext, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { KnowledgeSection } from './sections/KnowledgeSection';
import { ModelField, ModelParameters } from './sections/ModelSection';
import { OpeningSection } from './sections/OpeningSection';
import { AddToolButton, ToolSection } from './sections/ToolSection';
import {
    summarizeDataSource, summarizeKnowledge, summarizeOpening, summarizeParameters, summarizeSkills, summarizeTools,
} from './settingSummary';

export type InvalidSetting = 'model' | 'parameters' | 'opening';

interface SettingProps {
    /** Settings the last check rejected. A new array scrolls to the first one again. */
    invalid?: InvalidSetting[];
}

const NO_INVALID: InvalidSetting[] = [];

export default function Setting({ invalid = NO_INVALID }: SettingProps) {
    const { t } = useTranslation(['bs', 'dataSource']);
    const { appConfig } = useContext(locationContext);
    const { assistantState, dispatchAssistant } = useAssistantStore();
    const [openRows, setOpenRows] = useState<string[]>([]);

    useEffect(() => {
        if (!invalid.length) return;
        setOpenRows(rows => [...new Set([...rows, ...invalid])]);
        const frame = requestAnimationFrame(() => document.getElementById(settingRowId(invalid[0]))?.scrollIntoView({ block: 'nearest' }));
        return () => cancelAnimationFrame(frame);
    }, [invalid]);

    const emptyText = t('build.notAdded');
    const knowledgeInvalid = assistantState.reference_states?.some(row => row.target_type === 'knowledge_space' && !row.is_valid
        && assistantState.knowledge_list?.some(item => String(item.id) === row.target_id));

    return <Accordion type="multiple" value={openRows} onValueChange={setOpenRows} className="space-y-6">
        <div id={settingRowId('model')}>
            <SettingGroup title={t('build.model')}>
                <ModelField invalid={invalid.includes('model')} />
                <SettingRow value="parameters" label={t('build.modelParameters')} summary={summarizeParameters(assistantState, t)}>
                    <ModelParameters />
                </SettingRow>
            </SettingGroup>
        </div>
        <SettingGroup title={t('build.knowledgeAndData')}>
            <SettingRow value="knowledge" label={t('build.knowledgeBase')} summary={summarizeKnowledge(assistantState, t)} emptyText={emptyText}
                warning={knowledgeInvalid ? t('build.referenceInvalid') : undefined}>
                <KnowledgeSection />
            </SettingRow>
            <SettingRow value="data-source" label={t('dataSource:app.source')} summary={summarizeDataSource(assistantState, t)} emptyText={emptyText}>
                <div className="[&_.bisheng-label]:font-normal [&_.bisheng-label]:text-text-2"><DataSourceField
                    app={{ kind: 'assistant', id: String(assistantState.id), creatorId: assistantState.user_id }}
                    value={assistantState.data_source_config ?? null}
                    onChange={data_source_config => dispatchAssistant('setting', { data_source_config })} /></div>
            </SettingRow>
        </SettingGroup>
        <SettingGroup title={t('build.abilities')}>
            <SettingRow value="tools" label={t('build.assistantTools')} summary={summarizeTools(assistantState, t)} emptyText={emptyText}
                triggerTestId="assistant-tool-section" action={<AddToolButton />}>
                <ToolSection />
            </SettingRow>
            <SettingRow value="skills" label={t('assistantRuntime.skills')} summary={summarizeSkills(assistantState, t)} emptyText={emptyText}>
                <AssistantSkillSelect scope={{ assistant_id: String(assistantState.id) }}
                    value={assistantState.skill_bindings ?? []}
                    onChange={skill_bindings => dispatchAssistant('setting', { skill_bindings })} />
            </SettingRow>
        </SettingGroup>
        <SettingGroup title={t('build.conversation')}>
            <SettingRow value="opening" label={t('build.openingIntroduction')} summary={summarizeOpening(assistantState, t)} emptyText={emptyText}>
                <OpeningSection />
            </SettingRow>
            {appConfig.isPro && <AssistantSetting id={assistantState.id} type={3} variant="row" />}
            {/* F132: off by default (AC-69); the explanation is always visible (AC-75). */}
            <div className="py-2.5 pl-8 pr-2">
                <div className="flex items-center justify-between gap-2">
                    <label htmlFor="assistant-memory-enabled" className="text-body font-medium text-text-1">{t('build.assistantMemory')}</label>
                    <Switch id="assistant-memory-enabled" checked={!!assistantState.memory_enabled}
                        onCheckedChange={memory_enabled => dispatchAssistant('setting', { memory_enabled })} />
                </div>
                <p className="mt-1 text-caption text-text-2">{t('build.assistantMemoryDesc')}</p>
            </div>
        </SettingGroup>
    </Accordion>;
}
