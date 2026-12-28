import { ReferenceStateHint } from '@/components/bs-comp/formFields/ReferenceStateHint';
import KnowledgeSelect from '@/components/bs-comp/selectComponent/knowledge';
import { useAssistantStore } from '@/store/assistantStore';
import { Button, Switch } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { AppHint } from '../../../components/AppHint';
import { knowledgeLabel } from '../settingSummary';

export function KnowledgeSection() {
    const { t } = useTranslation();
    const { assistantState, dispatchAssistant } = useAssistantStore();
    const knowledge = assistantState.knowledge_list ?? [];
    const saved = new Map(knowledge.map(item => [String(item.id), item]));
    const references = (assistantState.reference_states ?? []).filter(row => row.target_type === 'knowledge_space');

    return <div className="space-y-3">
        <div className="space-y-2">
            <KnowledgeSelect
                type="file"
                multiple
                enableSpace
                tagMaxWidth={220}
                className="min-h-8 border-border-base bg-bg-page py-0.5 text-body shadow-none hover:border-border-deep"
                value={knowledge.map(item => ({
                    label: knowledgeLabel(item, t),
                    value: item.id,
                    // Existing type metadata is preserved; unknown hidden metadata stays unknown.
                    type: item.type === 3 ? 'space' : item.type === 1 ? 'qa' : item.type === 0 ? 'file' : undefined,
                }))}
                errorKeys={references.filter(row => !row.is_valid).map(row => row.target_id)}
                onChange={values => dispatchAssistant('setting', {
                    knowledge_list: values.map(item => saved.get(String(item.value)) ?? ({
                        name: item.label, id: item.value as number, type: item.type === 'space' ? 3 : item.type === 'qa' ? 1 : 0,
                    })),
                })}
            >
                {reload => <div className="flex justify-between">
                    <Link to="/filelib" target="_blank">
                        <Button variant="link"><Outlined.Plus size={16} />{t('build.createNewKnowledge')}</Button>
                    </Link>
                    <Button variant="link" onClick={() => reload()}><Outlined.Refresh size={16} />{t('build.refresh')}</Button>
                </div>}
            </KnowledgeSelect>
            <ReferenceStateHint states={references.filter(row => saved.has(row.target_id))} />
        </div>
        {/* F041: off searches with the author's rights, on with the rights of the person asking. */}
        <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1 text-body text-text-2">
                <label htmlFor="assistant-knowledge-auth">{t('build.userAuthVerification')}</label>
                <AppHint content={t('build.userAuthVerificationTips')} />
            </div>
            <Switch id="assistant-knowledge-auth" checked={!!assistantState.knowledge_auth}
                onCheckedChange={knowledge_auth => dispatchAssistant('setting', { knowledge_auth })} />
        </div>
    </div>;
}
