// @ts-strict-ignore
import { Label } from '@/components/bs-ui/label';
import { useSelectLabels } from '@/components/bs-comp/formFields/useSelectLabels';
import { useKnowledgeCandidates } from '@/components/bs-comp/selectComponent/useKnowledgeCandidates';
import { Select } from '@bisheng/ui';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useKnowledgeReferenceErrors } from '../../hooks/useKnowledgeReferenceErrors';

export default function KnowledgeQaSelectItem({ nodeId, data, onChange, onValidate, onVarEvent, i18nPrefix }) {
    const { t } = useTranslation('flow');
    const selectLabels = useSelectLabels();
    const candidates = useKnowledgeCandidates('qa');
    const [selection, setSelection] = useState(data.value);
    const [open, setOpen] = useState(false);
    const triggerRef = useRef<HTMLDivElement>(null);
    const value = selection.map(item => ({ label: item.label, value: item.key }));
    const saved = new Map(value.map(item => [String(item.value), item]));
    const options = candidates.options.map(item => ({ ...item, value: saved.get(String(item.value))?.value ?? item.value }));
    const known = new Set(options.map(item => String(item.value)));
    // Disabled placeholders retain labels and IDs without enabling a new binding.
    const displayed = [...options, ...value.filter(item => !known.has(String(item.value))).map(item => ({ ...item, disabled: true }))];
    const [error, setError] = useState(false);
    const referenceErrors = useKnowledgeReferenceErrors(nodeId, data.key, value.map(item => String(item.value)));
    useEffect(() => { setSelection(data.value); }, [data.value]);
    useEffect(() => {
        if (!open) return;
        const trigger = triggerRef.current;
        const canvas = trigger?.closest('.react-flow');
        if (!trigger || !canvas) return;
        // Canvas panning can stop mouse events before the popover sees an outside click.
        // The options are portaled to the body and do not pass through this listener.
        const handleCanvasPointerDown = (event: PointerEvent) => {
            if (event.target instanceof Node && !trigger.contains(event.target)) setOpen(false);
        };
        canvas.addEventListener('pointerdown', handleCanvasPointerDown, true);
        return () => canvas.removeEventListener('pointerdown', handleCanvasPointerDown, true);
    }, [open]);
    useEffect(() => {
        onValidate(() => {
            const missing = data.required && !data.value.length;
            setError(!!missing);
            return missing ? `${t(`${i18nPrefix}label`)} ${t('required')}` : false;
        });
        return () => onValidate(() => {});
    }, [data.value]);
    useEffect(() => {
        // Candidate absence does not establish deletion or revoke an existing saved slot.
        onVarEvent?.(() => '');
        return () => onVarEvent?.(() => {});
    }, [data.value]);
    return <div className="node-item mb-4">
        <Label className="flex items-center bisheng-label mb-2">
            {data.required && <span className="text-red-500">*</span>}{t(`${i18nPrefix}label`)}
        </Label>
        <div ref={triggerRef}>
            <Select {...selectLabels} id="knowledge-qaselect" multiple showSearch className="nodrag"
                status={error || referenceErrors.length ? 'error' : 'default'} value={value.map(item => item.value)} options={displayed}
                placeholder={t(`${i18nPrefix}placeholder`)} aria-label={t(`${i18nPrefix}label`)}
                onChange={(ids) => {
                    const next = ids.map(id => {
                        const old = selection.find(item => String(item.key) === String(id));
                        return old ?? { key: id, label: options.find(item => String(item.value) === String(id))?.label ?? String(id) };
                    });
                    setSelection(next);
                    onChange(next);
                }}
                open={open} onOpenChange={(nextOpen) => { setOpen(nextOpen); if (nextOpen) candidates.refresh(); }}
                onSearch={candidates.search} onLoadMore={candidates.loadMore} loading={candidates.loading} loadingMore={candidates.loadingMore} />
        </div>
        {referenceErrors.map(item => <p key={item.target_id} role="alert" className="text-xs text-red-500">
            {value.find(value => String(value.value) === item.target_id)?.label} (ID: {item.target_id}): {t('referencePreflight.reselect')}
        </p>)}
        {value.some(item => !known.has(String(item.value))) && <p className="text-xs text-text-3">{t('references.unconfirmed', { ns: 'bs' })}</p>}
    </div>;
}
