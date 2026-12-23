// @ts-strict-ignore
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Button, Textarea } from '@bisheng/ui';
import { Outlined } from "bisheng-icons";


import { Dialog,DialogTrigger } from "@/components/bs-ui/dialog";

import { useAssistantStore } from "@/store/assistantStore";

import { useEffect,useState } from "react";
import { useTranslation } from "react-i18next";
import AutoPromptDialog from "./AutoPromptDialog";
import { assistantRoleExample } from "./roleExample";
import { useInitialPromptStream } from "./useInitialPromptStream";

export default function Prompt({ canEdit = false }) {

    const { t } = useTranslation()

    const [open, setOpen] = useState(false);

    const { assistantState, dispatchAssistant } = useAssistantStore()

    // A new assistant gets its optimized prompt streamed straight into this panel
    const [isNew] = useState(() => Boolean(window.assistantCreate))
    useEffect(() => {
        delete window.assistantCreate
    }, [])
    const { streaming, promptStreaming } = useInitialPromptStream(isNew && canEdit)

    return <div className="flex min-w-0 flex-1 flex-col px-6 py-5 max-[1199px]:h-[45vh] max-[1199px]:min-h-[280px] max-[1199px]:flex-none">
        <div className="flex h-8 shrink-0 items-center justify-between gap-3">
            <div className="flex min-w-0 items-center">
                <h1 className="shrink-0 text-h4 font-medium text-text-1">{t('build.assistantPortrait')}</h1>
                {/* The panel is read-only while generating; a thinking model may stay silent for a minute */}
                {promptStreaming && <>
                    <LoadingState size="inline" className="ml-3 shrink-0" />
                    <span className="ml-1 truncate text-caption text-text-2" title={t('build.portraitGenerating')} data-testid="assistant-prompt-generating">{t('build.portraitGenerating')}</span>
                </>}
            </div>
            <Dialog open={open && canEdit} onOpenChange={(next) => canEdit && setOpen(next)}>
                <DialogTrigger asChild>
                    <Button variant="filled" size="small" className="shrink-0" disabled={!canEdit || streaming}><Outlined.Setting />{t('build.automaticOptimization')}</Button>
                </DialogTrigger>
                {open && <AutoPromptDialog onOpenChange={setOpen}></AutoPromptDialog>}
            </Dialog>
        </div>
        {/* The page itself is the field: no box, and the text lines up with the heading. */}
        <Textarea data-testid="assistant-prompt" aria-label={t('build.assistantPortrait')} value={assistantState.prompt} placeholder={assistantRoleExample()} disabled={!canEdit || promptStreaming}
            onInput={(e => dispatchAssistant('setPrompt', { prompt: e.target.value }))} borderless
            className="mt-3 min-h-0 flex-1" textareaClassName="h-full max-w-[72ch] resize-none px-0 disabled:text-text-1"></Textarea>
    </div>
};
