import { AssistantModelSelect } from '@/components/bs-comp/formFields/AssistantModelSelect';

interface ModelSelectProps {
    assistantId: string;
    value?: string | number | null;
    onChange: (value: string | null) => void;
}

export default function ModelSelect({ assistantId, value, onChange }: ModelSelectProps) {
    return <AssistantModelSelect scope={{ assistant_id: assistantId }} value={value} onChange={onChange} />;
}
