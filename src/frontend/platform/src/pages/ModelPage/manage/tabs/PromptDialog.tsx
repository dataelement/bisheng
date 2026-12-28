// @ts-strict-ignore
import { Button, Textarea } from "@bisheng/ui";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/bs-ui/dialog";
import { Label } from "@/components/bs-ui/label";
import { showApiError } from "@/controllers/request";

interface PromptDialogProps {
    value: string;
    onChange?: (value: string) => void;
    onSave: (value: string) => Promise<unknown>;
    label?: string;
    /** Help text shown under the label. */
    description?: string;
    /** Built-in prompt. When set, the dialog offers to put it back into the editor. */
    defaultValue?: string;
    maxLength?: number;
    /** Use the child itself as the trigger button instead of wrapping it in one. */
    asChild?: boolean;
    children: React.ReactNode;
}

export const PromptDialog = ({ value, onChange, onSave, label, description, defaultValue, maxLength, asChild = false, children }: PromptDialogProps) => {
    const { t } = useTranslation('model')
    const [open, setOpen] = useState(false)
    const [saving, setSaving] = useState(false)
    const savingRef = useRef(false)
    const modifyNotSavedRef = useRef(false)
    const [textValue, setTextValue] = useState(value)
    useEffect(() => {
        if (open) setTextValue(value)
    }, [value, open])

    const edit = (next: string) => {
        setTextValue(next)
        modifyNotSavedRef.current = true
    }

    const handleCancel = () => {
        if (modifyNotSavedRef.current) {
            return bsConfirm({
                title: t('model.cancelEdit'),
                desc: t('model.confirmCancelEdit'),
                onOk: (next) => {
                    next();
                    setOpen(false);
                    modifyNotSavedRef.current = false
                }
            })
        }
        setOpen(false);
    }

    const handleSave = async () => {
        if (savingRef.current) return;
        savingRef.current = true;
        setSaving(true);
        try {
            await onSave(textValue);
            modifyNotSavedRef.current = false;
            onChange?.(textValue);
            setOpen(false);
        } catch (error) {
            showApiError(error);
        } finally {
            savingRef.current = false;
            setSaving(false);
        }
    };

    return <Dialog open={open} onOpenChange={(next) => { if (!savingRef.current) setOpen(next); }}>
        <DialogTrigger asChild={asChild}>
            {children}
        </DialogTrigger>
        <DialogContent  className="sm:max-w-[625px] bg-background-login">
            <DialogHeader>
                <DialogTitle>{t('model.editPrompt')}</DialogTitle>
            </DialogHeader>
            <div>
                <Label className="bisheng-label">{label || t('model.docKnowledgeAbstractPrompt')}</Label>
                {description && <p className="mt-1 text-xs text-muted-foreground">{description}</p>}
                <Textarea value={textValue} maxLength={maxLength} onChange={(e) => edit(e.target.value)} rows={16} textareaClassName={"mt-1"} />
            </div>
            <DialogFooter>
                {defaultValue !== undefined && (
                    <Button className="sm:mr-auto" disabled={saving || textValue === defaultValue} variant="text" type="button" onClick={() => edit(defaultValue)}>
                        {t('model.restoreDefaultPrompt')}
                    </Button>
                )}
                <Button disabled={saving} variant="outlined" type="button" onClick={handleCancel} color="default">{t('model.cancel')}</Button>
                <Button disabled={saving} type="submit" onClick={() => { void handleSave(); }}>
                    {t('model.save')}
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
}
