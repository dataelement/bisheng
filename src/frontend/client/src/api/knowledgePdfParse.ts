interface PdfParseRange {
    min: number;
    max: number;
}

export interface PdfParseInfo {
    phase: "staged" | "queued" | "processing" | "terminal";
    page_count?: number | null;
    observed_at?: string | null;
    enqueued_at?: string | null;
    started_at?: string | null;
    elapsed_seconds?: number | null;
    estimate_seconds?: PdfParseRange | null;
    remaining_seconds?: PdfParseRange | null;
    estimated_completion_at?: { earliest: string; latest: string } | null;
    over_estimate?: boolean;
    is_long_estimate?: boolean;
}

export interface ObservedPdfParse extends PdfParseInfo {
    receivedAt: number;
}

export function observePdfParse(info?: PdfParseInfo | null): ObservedPdfParse | undefined {
    return info ? { ...info, receivedAt: performance.now() } : undefined;
}
