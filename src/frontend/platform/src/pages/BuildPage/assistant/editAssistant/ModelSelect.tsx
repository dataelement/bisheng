import { AssistantModelSelect } from '@/components/bs-comp/formFields/AssistantModelSelect';

interface ModelSelectProps {
    assistantId: string;
    value?: string | number | null;
    invalid?: boolean;
    onChange: (value: string | null) => void;
}

export default function ModelSelect({ assistantId, value, invalid, onChange }: ModelSelectProps) {
    return <div data-testid="assistant-model-select" data-selected={value != null && value !== '' ? 'true' : 'false'}>
        <AssistantModelSelect scope={{ assistant_id: assistantId }} value={value} onChange={onChange} status={invalid ? 'error' : 'default'} />
    </div>;
}
