interface StepMarkerProps {
    /** Zero-based position of the step. */
    index: number;
    done: boolean;
    current: boolean;
}

/** Numbered step circle, shared by the guide's rail and the setup tab of the system check page. */
export function StepMarker({ index, done, current }: StepMarkerProps) {
    const tone =
        done && !current
            ? "border-blue-main bg-blue-main text-white"
            : current
              ? "border-blue-main bg-bg-page text-blue-main ring-4 ring-blue-50"
              : "border-border-deep bg-bg-page text-text-3";
    return (
        <span aria-hidden className={`grid size-5 shrink-0 place-items-center rounded-full border-2 text-[11px] leading-4 ${tone}`}>
            {done && !current ? "✓" : index + 1}
        </span>
    );
}
