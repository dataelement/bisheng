import { TitleIconBg } from '@/components/bs-comp/cardComponent';
import ToolsSheet from '@/components/bs-comp/sheets/ToolsSheet';
import type { AssistantTool } from '@/types/assistant';
import { useAssistantStore } from '@/store/assistantStore';
import { Button } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';

export function AddToolButton() {
    const { t } = useTranslation();
    const { assistantState, dispatchAssistant } = useAssistantStore();
    const tools = assistantState.tool_list ?? [];
    return <ToolsSheet select={tools} onSelect={tool => dispatchAssistant('setting', { tool_list: [...tools, tool as AssistantTool] })}>
        <Button variant="text" color="default" size="small" iconOnly aria-label={t('build.addTool')} title={t('build.addTool')} data-testid="assistant-tool-add">
            <Outlined.Plus />
        </Button>
    </ToolsSheet>;
}

export function ToolSection() {
    const { t } = useTranslation();
    const { assistantState, dispatchAssistant } = useAssistantStore();
    const tools = assistantState.tool_list ?? [];
    const list = useRef<HTMLUListElement>(null);
    const handleRemove = (index: number) => {
        // The pressed button unmounts with its row; hand focus to a neighbour, or to the row header.
        const buttons = list.current?.querySelectorAll('button');
        const next = buttons?.[index + 1] ?? buttons?.[index - 1] ?? document.querySelector<HTMLElement>('[data-testid="assistant-tool-section"]');
        dispatchAssistant('setting', { tool_list: tools.filter((_, position) => position !== index) });
        next?.focus();
    };
    if (!tools.length) return <p className="text-body text-text-3">{t('build.notAdded')}</p>;
    return <ul ref={list}>
        {tools.map((tool, index) => <li key={tool.id} data-testid="assistant-tool-row" className="flex h-9 items-center gap-2">
            <TitleIconBg id={tool.id} className="size-6 shrink-0"><Outlined.Hammer size={14} /></TitleIconBg>
            <span className="min-w-0 flex-1 truncate text-body text-text-1" title={tool.name}>{tool.name}</span>
            <Button variant="text" color="default" size="small" iconOnly aria-label={t('build.removeTool', { name: tool.name })}
                onClick={() => handleRemove(index)}>
                <Outlined.Close />
            </Button>
        </li>)}
    </ul>;
}
