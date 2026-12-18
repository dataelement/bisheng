/**
 * App card surface, shared by the app centre, the app square and the app info
 * panel. Geometry follows the knowledge-space cards
 * (`pages/knowledge/home/vnext/KnowledgeHomeCard.module.css`): 24px radius and
 * the fill-1 surface — an app card and a space card sit in the same product and
 * have to read as one family. Padding is 12px, one step tighter than the space
 * card's 16px, so a 36px icon row + a one-line 14px description with 12px
 * margins + a 24px action row fit the 140px card height the design calls for.
 *
 * Static surface only: the hover state and the 140px card height belong to
 * the card that is clickable, not to the info panel that reuses this.
 */
export const appCardSurfaceClassName = [
  'rounded-3xl bg-fill-1 p-3',
].join(' ');

/**
 * Card grid, same arrangement as the knowledge-space grid
 * (`KnowledgeHomeNext.module.css`: `auto-fill` against a 300px minimum, 24px
 * gutters). Columns come from the container width, so every surface that lays
 * out app cards gets the same counts without counting columns in JS.
 */
export const appCardGridClassName =
  'grid gap-6 [grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr))]';
