import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { AssistantModelSelect } from '@/components/bs-comp/formFields/AssistantModelSelect';
import { AssistantSkillSelect } from '@/components/bs-comp/formFields/AssistantSkillSelect';
import type { SkillBinding } from '@/controllers/API/assistantRuntime';
import { useKnowledgeReferenceErrors } from '../../hooks/useKnowledgeReferenceErrors';

function useScope(nodeId: string) {
    const { id } = useParams();
    const version = (window as Window & { flow_version?: number }).flow_version;
    return { workflow_id: id, node_id: nodeId, version_id: version };
}

interface AssistantModelItemProps {
    nodeId: string;
    value?: string | number | null;
    onChange: (value: string | null) => void;
    onValidate: (validate: () => string | false | void) => void;
}

export function AssistantModelItem({ nodeId, value, onChange, onValidate }: AssistantModelItemProps) {
    const { t } = useTranslation();
    const [invalid, setInvalid] = useState(false);
    const referenceErrors = useKnowledgeReferenceErrors(nodeId, 'model_id', value ? [String(value)] : []);
    useEffect(() => {
        onValidate(() => {
            setInvalid(!value);
            return value ? false : `${t('build.model')} ${t('required')}`;
        });
        return () => onValidate(() => {});
    }, [onValidate, value, t]);
    return <div className="node-item mb-4 space-y-2">
        <div className="bisheng-label">{t('build.model')}</div>
        <AssistantModelSelect scope={useScope(nodeId)} value={value} onChange={onChange} defaultFirst status={invalid || referenceErrors.length ? 'error' : 'default'} />
        {referenceErrors.length > 0 && <p role="alert" className="text-body-sm text-danger">{t('references.unavailable')}</p>}
    </div>;
}

interface AssistantSkillsItemProps {
    nodeId: string;
    value: SkillBinding[];
    onChange: (value: SkillBinding[]) => void;
}

export function AssistantSkillsItem({ nodeId, value, onChange }: AssistantSkillsItemProps) {
    const { t } = useTranslation();
    const referenceErrors = useKnowledgeReferenceErrors(nodeId, 'skill_bindings', (value ?? []).map(row => String(row.skill_id)));
    return <div className="node-item mb-4 space-y-2">
        <div className="bisheng-label">{t('assistantRuntime.skills')}</div>
        <AssistantSkillSelect scope={useScope(nodeId)} value={value ?? []} onChange={onChange} invalidIds={referenceErrors.map(row => row.target_id)} />
    </div>;
}
