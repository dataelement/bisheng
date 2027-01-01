import { useEffect, useState } from "react";
import { Button, Modal, Textarea } from "@bisheng/ui";
import useLocalize from "~/hooks/useLocalize";

const MAX_MESSAGE_LENGTH = 20000;

interface MessageEditModalProps {
    open: boolean;
    initialText: string;
    onOpenChange: (open: boolean) => void;
    onSubmit: (text: string) => Promise<{ ok: boolean; error?: string }>;
}

export function MessageEditModal({ open, initialText, onOpenChange, onSubmit }: MessageEditModalProps) {
    const localize = useLocalize();
    const [text, setText] = useState(initialText);
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState("");

    useEffect(() => {
        if (!open) return;
        setText(initialText);
        setError("");
        setSubmitting(false);
    }, [open, initialText]);

    const submitDisabled = submitting || !text.trim() || text.length > MAX_MESSAGE_LENGTH;

    const handleSubmit = async () => {
        if (submitDisabled) return;
        setSubmitting(true);
        setError("");
        try {
            const result = await onSubmit(text.trim());
            if (result.ok) {
                onOpenChange(false);
                return;
            }
            setError(result.error || localize("dshChat.editFailed"));
        } catch (cause) {
            setError(cause instanceof Error && cause.message ? cause.message : localize("dshChat.editFailed"));
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <Modal
            open={open}
            onOpenChange={(next) => { if (!next) onOpenChange(false); }}
            title={localize("dshChat.editMessage")}
            description={localize("dshChat.editDescription")}
            size="medium"
            submitting={submitting}
            closeLabel={localize("com_ui_close")}
            footer={<>
                <Button color="default" variant="outlined" disabled={submitting} onClick={() => onOpenChange(false)}>
                    {localize("com_ui_cancel")}
                </Button>
                <Button loading={submitting} disabled={submitDisabled} onClick={() => void handleSubmit()}>
                    {submitting ? localize("dshChat.editSending") : localize("dshChat.editSend")}
                </Button>
            </>}
        >
            <Textarea
                autoFocus
                aria-label={localize("dshChat.editMessage")}
                value={text}
                onChange={(event) => setText(event.target.value)}
                placeholder={localize("dshChat.editPlaceholder")}
                maxLength={MAX_MESSAGE_LENGTH}
                showCount
                rows={6}
                disabled={submitting}
                className="min-h-[168px]"
                onKeyDown={(event) => {
                    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                        event.preventDefault();
                        void handleSubmit();
                    }
                }}
            />
            {error && <p role="alert" className="mt-2 text-caption text-danger">{error}</p>}
        </Modal>
    );
}
