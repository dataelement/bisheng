import { Tooltip } from "@bisheng/ui"
import { useState } from "react"

/** One line of text; the full text shows on hover only when it is cut off. */
export function ClippedText({ children }: { children: string }) {
    const [clipped, setClipped] = useState(false)
    return (
        <Tooltip content={children} disabled={!clipped} contentClassName="max-w-[420px]">
            <span
                className="block truncate"
                onPointerEnter={(event) => setClipped(event.currentTarget.scrollWidth > event.currentTarget.clientWidth)}
            >
                {children}
            </span>
        </Tooltip>
    )
}
