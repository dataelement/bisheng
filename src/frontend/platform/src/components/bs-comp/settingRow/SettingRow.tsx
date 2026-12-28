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

const LABEL = 'text-body font-medium text-text-1';

/** One line per setting: name on the left, current value on the right. Expands in place to edit. */
export function SettingRow({ value, label, summary, emptyText, warning, action, triggerTestId, contentClassName, children }: SettingRowProps) {
    return <AccordionItem value={value} id={settingRowId(value)} className="group/row border-b-0">
        <div className="relative flex h-12 items-center gap-2 px-4 transition-colors hover:bg-fill-1">
            <AccordionPrimitive.Header className="flex min-w-0 flex-1">
                {/* The pseudo-element stretches the button over the whole row, chevron included; `action` sits above it. */}
                <AccordionPrimitive.Trigger data-testid={triggerTestId} title={summary?.text}
                    className="flex min-w-0 flex-1 items-center gap-4 text-left outline-none after:absolute after:inset-0 after:rounded-xl after:content-[''] focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-blue-500">
                    <span className={cn(LABEL, 'max-w-[50%] shrink-0 truncate')}>{label}</span>
                    {summary
                        ? <span className="flex min-w-0 flex-1 justify-end gap-1 text-body text-text-2">
                            <span className="truncate">{summary.text}</span>
                            {summary.suffix && <span className={cn('shrink-0', summary.divided && 'relative ml-2 pl-3 before:absolute before:inset-y-1 before:left-0 before:w-px before:bg-border-deep')}>{summary.suffix}</span>}
                        </span>
                        : emptyText && <span className="min-w-0 flex-1 truncate text-right text-body text-text-3">{emptyText}</span>}
                </AccordionPrimitive.Trigger>
            </AccordionPrimitive.Header>
            {warning && <Tooltip content={warning}>
                <span role="img" aria-label={warning} tabIndex={0} className="relative z-10 inline-flex shrink-0"><Outlined.Attention aria-hidden className="size-4 text-warning" /></span>
            </Tooltip>}
            {action && <div className="relative z-10 flex shrink-0 items-center gap-1">{action}</div>}
            <Outlined.Right aria-hidden className="size-4 shrink-0 text-text-3 transition-transform duration-200 group-data-[state=open]/row:rotate-90 motion-reduce:transition-none" />
        </div>
        <AccordionContent className={cn('border-t border-border-base bg-fill-1 p-4 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-top-1 motion-safe:duration-200', contentClassName)}>
            {children}
        </AccordionContent>
    </AccordionItem>;
}

interface SettingSwitchRowProps {
    label: string;
    /** Id of the switch, when the label should toggle it. */
    htmlFor?: string;
    description: string;
    /** The switch, and any button that belongs to it. */
    children: ReactNode;
}

/** A setting that is only on or off: it says what it does and never expands. */
export function SettingSwitchRow({ label, htmlFor, description, children }: SettingSwitchRowProps) {
    return <div className="px-4 py-3">
        <div className="flex min-h-6 items-center justify-between gap-4">
            <label htmlFor={htmlFor} className={LABEL}>{label}</label>
            <div className="flex shrink-0 items-center gap-2">{children}</div>
        </div>
        <p className="mt-1 text-caption text-text-2">{description}</p>
    </div>;
}

interface SettingGroupProps {
    title: string;
    children: ReactNode;
}

/** A titled, bordered list of rows. */
export function SettingGroup({ title, children }: SettingGroupProps) {
    return <section aria-label={title}>
        <h2 className="mb-2 px-4 text-caption text-text-2">{title}</h2>
        <div className="divide-y divide-border-base overflow-hidden rounded-xl border border-border-base bg-bg-page">{children}</div>
    </section>;
}
