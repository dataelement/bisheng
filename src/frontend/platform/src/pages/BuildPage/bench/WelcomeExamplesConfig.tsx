import { getDefaultWelcomeExamples, type WelcomeExample } from "@bisheng/chat/welcome-examples";
import { Button, Input, Modal, Switch, Tag, Textarea } from "@bisheng/ui";
import { DragDropContext, Draggable, Droppable, type DropResult } from "@hello-pangea/dnd";
import { Outlined } from "bisheng-icons";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { generateUUID } from "@/components/bs-ui/utils";

// Same limits as the backend's WelcomeExample / WelcomeExamplesConfig.
const MAX_EXAMPLES = 20;
const MAX_TITLE = 50;
const MAX_PROMPT = 5000;

interface WelcomeExamplesConfigProps {
    /** null = the built-in examples */
    items: WelcomeExample[] | null;
    onChange: (items: WelcomeExample[] | null) => void;
}

export function WelcomeExamplesConfig({ items, onChange }: WelcomeExamplesConfigProps) {
    const { t, i18n } = useTranslation();
    const [draft, setDraft] = useState<WelcomeExample | null>(null);
    const examples = items ?? getDefaultWelcomeExamples(i18n.language);

    const handleDragEnd = ({ source, destination }: DropResult) => {
        if (!destination || destination.index === source.index) return;
        const next = [...examples];
        const [moved] = next.splice(source.index, 1);
        next.splice(destination.index, 0, moved);
        onChange(next);
    };

    const handleSubmit = (example: WelcomeExample) => {
        const exists = examples.some((item) => item.id === example.id);
        onChange(exists ? examples.map((item) => (item.id === example.id ? example : item)) : [...examples, example]);
        setDraft(null);
    };

    const handleRestore = () => {
        bsConfirm({
            title: t("chatConfig.welcomeExamples.restore"),
            desc: t("chatConfig.welcomeExamples.restoreConfirm"),
            onOk(next) {
                onChange(null);
                next();
            },
        });
    };

    return (
        <div>
            <p className="mb-3 text-xs text-muted-foreground">{t("chatConfig.welcomeExamples.hint")}</p>
            {examples.length === 0 ? (
                <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
                    {t("chatConfig.welcomeExamples.empty")}
                </p>
            ) : (
                <DragDropContext onDragEnd={handleDragEnd}>
                    <Droppable droppableId="welcomeExamples">
                        {(list) => (
                            <ul {...list.droppableProps} ref={list.innerRef} className="rounded-lg border bg-white">
                                {examples.map((example, index) => (
                                    <Draggable key={example.id} draggableId={example.id} index={index}>
                                        {(row, snapshot) => (
                                            <li
                                                ref={row.innerRef}
                                                {...row.draggableProps}
                                                className={`flex items-center gap-3 px-3 py-1.5 text-sm ${snapshot.isDragging ? "bg-blue-50 shadow-md" : ""}`}
                                            >
                                                <span {...row.dragHandleProps} aria-label={t("chatConfig.welcomeExamples.drag")}>
                                                    <Outlined.Drag className="h-4 w-4 text-gray-400" />
                                                </span>
                                                <span className="w-56 shrink-0 truncate" title={example.title}>{example.title}</span>
                                                <span className="w-20 shrink-0">
                                                    {example.deepResearch && <Tag size="small">{t("chatConfig.taskModeFullName")}</Tag>}
                                                </span>
                                                <span className="min-w-0 flex-1 truncate text-muted-foreground" title={example.prompt}>
                                                    {example.prompt}
                                                </span>
                                                <Button
                                                    type="button"
                                                    variant="text"
                                                    color="default"
                                                    aria-label={`${t("edit")} ${example.title}`}
                                                    onClick={() => setDraft(example)}
                                                >
                                                    <Outlined.Edit className="h-4 w-4" />
                                                </Button>
                                                <Button
                                                    type="button"
                                                    variant="text"
                                                    color="default"
                                                    aria-label={`${t("delete")} ${example.title}`}
                                                    onClick={() => onChange(examples.filter((item) => item.id !== example.id))}
                                                >
                                                    <Outlined.Delete className="h-4 w-4" />
                                                </Button>
                                            </li>
                                        )}
                                    </Draggable>
                                ))}
                                {list.placeholder}
                            </ul>
                        )}
                    </Droppable>
                </DragDropContext>
            )}
            <div className="mt-3 flex items-center gap-2">
                <Button
                    type="button"
                    variant="outlined"
                    color="default"
                    disabled={examples.length >= MAX_EXAMPLES}
                    onClick={() => setDraft({ id: generateUUID(16), title: "", prompt: "", deepResearch: false })}
                >
                    {t("chatConfig.welcomeExamples.add")}
                </Button>
                {items && (
                    <Button type="button" variant="text" color="default" onClick={handleRestore}>
                        {t("chatConfig.welcomeExamples.restore")}
                    </Button>
                )}
                <span className="text-xs text-muted-foreground">{examples.length}/{MAX_EXAMPLES}</span>
            </div>
            {draft && <ExampleDialog key={draft.id} initial={draft} onSubmit={handleSubmit} onClose={() => setDraft(null)} />}
        </div>
    );
}

interface ExampleDialogProps {
    initial: WelcomeExample;
    onSubmit: (example: WelcomeExample) => void;
    onClose: () => void;
}

function ExampleDialog({ initial, onSubmit, onClose }: ExampleDialogProps) {
    const { t } = useTranslation();
    const fieldId = useId();
    const [example, setExample] = useState(initial);
    const title = example.title.trim();
    const prompt = example.prompt.trim();
    const isValid = title && title.length <= MAX_TITLE && prompt && prompt.length <= MAX_PROMPT;

    return (
        <Modal
            open
            onOpenChange={(open) => !open && onClose()}
            title={t(initial.title ? "chatConfig.welcomeExamples.edit" : "chatConfig.welcomeExamples.add")}
            closeLabel={t("close")}
            maskClosable={false}
            footer={
                <>
                    <Button variant="outlined" color="default" onClick={onClose}>{t("cancel")}</Button>
                    <Button disabled={!isValid} onClick={() => onSubmit({ ...example, title, prompt })}>{t("confirm")}</Button>
                </>
            }
        >
            <div className="space-y-4">
                <div>
                    <label htmlFor={`${fieldId}-title`} className="mb-1 block text-sm">{t("chatConfig.welcomeExamples.name")}</label>
                    <Input
                        id={`${fieldId}-title`}
                        value={example.title}
                        maxLength={MAX_TITLE}
                        showCount
                        onChange={(event) => setExample({ ...example, title: event.target.value })}
                    />
                </div>
                <div>
                    <label htmlFor={`${fieldId}-prompt`} className="mb-1 block text-sm">{t("chatConfig.welcomeExamples.prompt")}</label>
                    <Textarea
                        id={`${fieldId}-prompt`}
                        value={example.prompt}
                        maxLength={MAX_PROMPT}
                        showCount
                        textareaClassName="min-h-48"
                        onChange={(event) => setExample({ ...example, prompt: event.target.value })}
                    />
                </div>
                <div className="flex items-center gap-2">
                    <Switch
                        id={`${fieldId}-research`}
                        checked={example.deepResearch}
                        onCheckedChange={(deepResearch) => setExample({ ...example, deepResearch })}
                    />
                    <label htmlFor={`${fieldId}-research`} className="text-sm">{t("chatConfig.welcomeExamples.deepResearch")}</label>
                </div>
            </div>
        </Modal>
    );
}
