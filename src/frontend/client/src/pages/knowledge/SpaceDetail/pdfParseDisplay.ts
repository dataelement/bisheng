import type { ObservedPdfParse } from "~/api/knowledgePdfParse";

interface PdfParseDisplay {
    pageCount?: number;
    estimating?: boolean;
    elapsedMinutes?: number;
    remainingMinutes?: { min: number; max: number };
    overdue?: boolean;
    longEstimate?: boolean;
}

export function getPdfParseDisplay(
    info: ObservedPdfParse,
    phase: "queued" | "processing" | undefined,
    now: number,
): PdfParseDisplay {
    const display: PdfParseDisplay = { pageCount: info.page_count ?? undefined };
    if (!phase || info.phase !== phase) return display;

    const secondsSinceObservation = Math.max(0, now - info.receivedAt) / 1000;
    const observationTime = Date.parse(info.observed_at ?? "");
    // Keep one timeline across queueing, worker start and list refreshes.
    const ageAtObservation = (observationTime - Date.parse(info.enqueued_at ?? "")) / 1000;
    const age = Math.max(0, Number.isFinite(ageAtObservation) ? ageAtObservation : info.elapsed_seconds ?? 0)
        + secondsSinceObservation;
    if (age < 10) {
        display.estimating = true;
        return display;
    }
    if (age >= 30) display.elapsedMinutes = Math.floor(age / 60);

    const deadline = info.estimated_completion_at;
    const lower = (Date.parse(deadline?.earliest ?? "") - observationTime) / 1000 - secondsSinceObservation;
    const upper = (Date.parse(deadline?.latest ?? "") - observationTime) / 1000 - secondsSinceObservation;
    if (info.over_estimate || upper <= 0) {
        display.overdue = true;
    } else if (Number.isFinite(lower) && Number.isFinite(upper) && lower <= upper) {
        display.remainingMinutes = { min: Math.max(1, Math.ceil(lower / 60)), max: Math.ceil(upper / 60) };
        display.longEstimate = phase === "queued" && info.is_long_estimate === true;
    }
    return display;
}
