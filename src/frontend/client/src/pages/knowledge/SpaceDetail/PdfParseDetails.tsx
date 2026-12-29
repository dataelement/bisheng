import { type ReactElement, useSyncExternalStore } from "react";
import { FileStatus, FileType, type KnowledgeFile } from "~/api/knowledge";
import { Tooltip, TooltipContent, TooltipTrigger } from "~/components/ui/Tooltip2";
import { useLocalize } from "~/hooks";
import { getPdfParseDisplay } from "./pdfParseDisplay";

// Only visible in-flight files subscribe, sharing a single clock across the list.
const clockListeners = new Set<() => void>();
let clock = 0;
let clockInterval: ReturnType<typeof setInterval> | undefined;

function subscribeClock(listener: () => void) {
    clockListeners.add(listener);
    if (!clockInterval) {
        clock = performance.now();
        clockInterval = setInterval(() => {
            clock = performance.now();
            clockListeners.forEach((onTick) => onTick());
        }, 1_000);
    }
    return () => {
        clockListeners.delete(listener);
        if (clockListeners.size === 0) {
            clearInterval(clockInterval);
            clockInterval = undefined;
        }
    };
}

const getClock = () => clock;
const getInitialClock = () => 0;
const subscribeIdle = () => () => {};

type ParseFile = Pick<KnowledgeFile, "type" | "status" | "pdfParse">;

export function hasActiveParse(file: ParseFile) {
    return Boolean(file.pdfParse) && (file.status === FileStatus.WAITING
        || file.status === FileStatus.PROCESSING || file.status === FileStatus.REBUILDING);
}

interface PdfParseDetailsProps {
    file: ParseFile;
    children?: ReactElement;
}

export function PdfParseDetails({ file, children }: PdfParseDetailsProps) {
    const localize = useLocalize();
    const info = file.pdfParse;
    const phase = hasActiveParse(file) && (info?.phase === "queued" || info?.phase === "processing")
        ? info.phase : undefined;
    const ticking = Boolean(phase);
    const now = useSyncExternalStore(ticking ? subscribeClock : subscribeIdle, getClock, getInitialClock);
    if (!info) return children ?? null;

    const display = getPdfParseDisplay(info, phase, now);
    const pieces: string[] = [];
    if (file.type === FileType.PDF && display.pageCount != null) {
        pieces.push(localize("com_knowledge.pdf_parse.pages", { count: display.pageCount }));
    }
    if (display.estimating) pieces.push(localize("com_knowledge.pdf_parse.estimating"));
    if (display.elapsedMinutes != null) {
        pieces.push(display.elapsedMinutes === 0
            ? localize("com_knowledge.pdf_parse.elapsed_under_minute")
            : localize("com_knowledge.pdf_parse.elapsed", { count: display.elapsedMinutes }));
    }
    if (display.overdue) {
        pieces.push(localize(phase === "queued"
            ? "com_knowledge.pdf_parse.overdue_queued"
            : "com_knowledge.pdf_parse.overdue_processing"));
    }
    if (display.remainingMinutes) {
        const { min, max } = display.remainingMinutes;
        const duration = min === max
            ? localize("com_knowledge.pdf_parse.duration", { count: max })
            : localize("com_knowledge.pdf_parse.duration_range", { min, max });
        const label = phase === "queued" ? "queued_estimate" : "processing_estimate";
        pieces.push(localize(`com_knowledge.pdf_parse.${label}`, { duration }));
        if (display.longEstimate) pieces.push(localize("com_knowledge.pdf_parse.long_estimate"));
    }
    if (file.status === FileStatus.SUCCESS && info.phase === "terminal") {
        pieces.push(localize("com_knowledge.pdf_parse.complete"));
    }

    if (!pieces.length) return children ?? null;
    const text = pieces.join(" · ");
    if (children) {
        return (
            <Tooltip delayDuration={100}>
                <TooltipTrigger asChild>
                    <span tabIndex={0} className="inline-flex shrink-0">{children}</span>
                </TooltipTrigger>
                <TooltipContent side="top" className="max-w-[250px] break-words tabular-nums">
                    {text}
                </TooltipContent>
            </Tooltip>
        );
    }
    return <span className="block min-w-0 break-words text-caption text-text-3 tabular-nums" title={text}>{text}</span>;
}
