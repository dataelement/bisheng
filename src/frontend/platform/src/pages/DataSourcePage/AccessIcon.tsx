import type { ColumnAccess } from "@/controllers/API/dataSource";
import { Outlined } from "bisheng-icons";
import type { SVGProps } from "react";

export const ACCESS: ColumnAccess[] = ["visible", "masked", "hidden"];

/** Half of the value is covered. The icon set has no such glyph. */
function HalfCovered({ size, ...props }: SVGProps<SVGSVGElement> & { size: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" {...props}>
      <circle cx="8" cy="8" r="5.5" stroke="currentColor" strokeWidth="1.2" />
      <path d="M8 2.5a5.5 5.5 0 0 1 0 11Z" fill="currentColor" />
    </svg>
  );
}

const ICONS = { visible: Outlined.Eye, masked: HalfCovered, hidden: Outlined.EyeClose };
const TONES = { visible: "text-text-2", masked: "text-warning", hidden: "text-text-4" };

/** Shape carries the meaning; the color only helps to scan. */
export function AccessIcon({ access }: { access: ColumnAccess }) {
  const Icon = ICONS[access];
  return <Icon size={16} className={`shrink-0 ${TONES[access]}`} aria-hidden />;
}
