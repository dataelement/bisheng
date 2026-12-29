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
    it.each(["queued", "processing"] as const)("delays estimates and elapsed time while %s", (phase) => {
        const info = { ...sample, phase, enqueued_at: sample.observed_at, elapsed_seconds: 0 };
        expect(getPdfParseDisplay(info, phase, 10_099)).toEqual({ pageCount: 120, estimating: true });
        const expected = { pageCount: 120, remainingMinutes: { min: 6, max: 10 }, longEstimate: false };
        expect(getPdfParseDisplay(info, phase, 10_100)).toEqual(expected);
        expect(getPdfParseDisplay(info, phase, 30_099)).toEqual(expected);
        expect(getPdfParseDisplay(info, phase, 30_100)).toEqual({ ...expected, elapsedMinutes: 0 });
    });

    it("counts queue time after a one-page file starts processing and the list refreshes", () => {
        const info = {
            ...sample, page_count: 1, enqueued_at: "2026-12-12T01:01:25Z",
            started_at: sample.observed_at, elapsed_seconds: 0,
        };
        expect(getPdfParseDisplay(info, "processing", info.receivedAt)).toMatchObject({
            elapsedMinutes: 0,
            remainingMinutes: { min: 6, max: 10 },
        });
    });

    it("hides even an overdue estimate during the first ten seconds", () => {
        const info = { ...sample, enqueued_at: sample.observed_at, over_estimate: true };
        expect(getPdfParseDisplay(info, "processing", 100)).toEqual({ pageCount: 120, estimating: true });
        expect(getPdfParseDisplay(info, undefined, 100)).toEqual({ pageCount: 120 });
    });

    it("updates elapsed and remaining time from the server observation", () => {
        const display = getPdfParseDisplay(sample, "processing", 60_100);
        expect(display.overdue).toBeFalsy();
        expect(display).toMatchObject({
            pageCount: 120,
            elapsedMinutes: 3,
            remainingMinutes: { min: 5, max: 9 },
        });
    });

    it("replaces an exhausted estimate while the worker is still running", () => {
        const display = getPdfParseDisplay(sample, "processing", 660_100);
        expect(display.remainingMinutes).toBeUndefined();
        expect(display).toMatchObject({
            elapsedMinutes: 13,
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
            enqueued_at: "2026-12-12T01:01:45Z",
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
