import type { ObservedPdfParse } from "~/api/knowledgePdfParse";
import { getPdfParseDisplay } from "./pdfParseDisplay";

const sample: ObservedPdfParse = {
    phase: "processing",
    page_count: 120,
    observed_at: "2026-12-12T01:02:00Z",
    started_at: "2026-12-12T01:00:00Z",
    elapsed_seconds: 120,
    estimated_completion_at: {
        earliest: "2026-12-12T01:08:00Z",
        latest: "2026-12-12T01:12:00Z",
    },
    receivedAt: 100,
};

describe("PDF parse display", () => {
    it("updates elapsed and remaining time from the server observation", () => {
        expect(getPdfParseDisplay(sample, "processing", 60_100)).toMatchObject({
            pageCount: 120,
            elapsedMinutes: 3,
            remainingMinutes: { min: 5, max: 9 },
            overdue: false,
        });
    });

    it("replaces an exhausted estimate while the worker is still running", () => {
        expect(getPdfParseDisplay(sample, "processing", 660_100)).toMatchObject({
            elapsedMinutes: 13,
            remainingMinutes: undefined,
            overdue: true,
        });
    });

    it("drops a previously visible countdown when the file reaches a terminal state", () => {
        expect(getPdfParseDisplay(sample, undefined, 60_100)).toEqual({ pageCount: 120 });
    });

    it("shows only page count when a queued file has no estimate", () => {
        expect(getPdfParseDisplay({
            ...sample,
            phase: "queued",
            estimated_completion_at: null,
            elapsed_seconds: null,
            started_at: null,
        }, "queued", 100)).toEqual({ pageCount: 120 });
    });

    it("leaves a queued countdown in place until the server confirms it has begun", () => {
        expect(getPdfParseDisplay({
            ...sample,
            phase: "queued",
            is_long_estimate: true,
        }, "queued", 100)).toMatchObject({
            remainingMinutes: { min: 6, max: 10 },
            longEstimate: true,
        });
    });
});
