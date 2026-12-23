import { AccordionContent, AccordionItem } from '@/components/bs-ui/accordion';
import * as AccordionPrimitive from '@radix-ui/react-accordion';
import { cn, Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import type { ReactNode } from 'react';

/** What a collapsed row says about its current configuration. */
export interface SettingRowSummary {
    text: string;
    /** Stays visible when a long `text` is truncated, e.g. the total. */
    suffix?: string;
    /** The suffix is a separate fact rather than the end of `text`. */
    divided?: boolean;
}

interface SettingRowProps {
    /** Accordion value; also the anchor used to scroll to the row. */
    value: string;
    label: ReactNode;
    /** Leave out for a row whose state is already shown by `action`. */
    summary?: SettingRowSummary | null;
    emptyText?: string;
    /** Something inside needs attention; read out and shown as a tooltip. */
    warning?: string;
    /** Controls beside the trigger. They must not be nested in it: it is a button. */
    action?: ReactNode;
    triggerTestId?: string;
    contentClassName?: string;
    children: ReactNode;
}

export const settingRowId = (value: string) => `setting-row-${value}`;

// A fixed column lines the values up; a row without a value lets its name run on.
const LABEL = 'truncate text-body font-medium text-text-1';

/** One line per setting: name, current value, optional controls. Expands in place to edit. */
export function SettingRow({ value, label, summary, emptyText, warning, action, triggerTestId, contentClassName, children }: SettingRowProps) {
    return <AccordionItem value={value} id={settingRowId(value)} className="border-b-0">
        <div className="flex h-11 items-center rounded-md pr-2 transition-colors hover:bg-fill-1">
            <AccordionPrimitive.Header className="flex min-w-0 flex-1">
                <AccordionPrimitive.Trigger data-testid={triggerTestId}
                    className="group flex h-11 min-w-0 flex-1 items-center gap-2 rounded-md px-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500">
                    <Outlined.Right aria-hidden className="size-4 shrink-0 text-text-3 transition-transform duration-200 group-data-[state=open]:rotate-90 motion-reduce:transition-none" />
                    <span className={cn(LABEL, (summary || emptyText) && 'w-28 shrink-0')}>{label}</span>
                    {summary
                        ? <span className="flex min-w-0 flex-1 gap-1 text-body text-text-2">
                            <span className="truncate" title={summary.text}>{summary.text}</span>
                            {summary.suffix && <span className={cn('shrink-0', summary.divided && 'relative ml-2 pl-3 before:absolute before:inset-y-1 before:left-0 before:w-px before:bg-border-deep')}>{summary.suffix}</span>}
                        </span>
                        : emptyText && <span className="truncate text-body text-text-3">{emptyText}</span>}
                </AccordionPrimitive.Trigger>
            </AccordionPrimitive.Header>
            {warning && <Tooltip content={warning}>
                <span role="img" aria-label={warning} tabIndex={0} className="ml-2 inline-flex shrink-0"><Outlined.Attention aria-hidden className="size-4 text-warning" /></span>
            </Tooltip>}
            {action && <div className="ml-2 flex shrink-0 items-center gap-1">{action}</div>}
        </div>
        <AccordionContent className={cn('pb-4 pl-8 pr-2 pt-1 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-top-1 motion-safe:duration-200', contentClassName)}>
            {children}
        </AccordionContent>
    </AccordionItem>;
}

interface SettingGroupProps {
    title: string;
    children: ReactNode;
}

export function SettingGroup({ title, children }: SettingGroupProps) {
    return <section aria-label={title}>
        <h2 className="mb-1 px-2 text-caption text-text-3">{title}</h2>
        {children}
    </section>;
}
