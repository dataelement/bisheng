/**
 * App card surface, shared by the app centre, the app square and the app info
 * panel. Geometry follows the knowledge-space cards
 * (`pages/knowledge/home/vnext/KnowledgeHomeCard.module.css`): 24px radius, the
 * fill-1 surface and 16px padding — an app card and a space card sit in the same
 * product and have to read as one family.
 *
 * At 140px card height that leaves 16 + 38 (icon row) + 8 + 22 (one-line
 * description) + 12 + 24 (action row) + 16 = 136px, with the remaining pixels
 * going to the auto margin that pins the action row to the bottom.
 *
 * Static surface only: the hover state and the 140px card height belong to
 * the card that is clickable, not to the info panel that reuses this.
 */
export const appCardSurfaceClassName = [
  // `app-card` is the hook for the desktop dark-surface treatment in
  // `desktop-cards.css` (the knowledge-space card's colour mix).
  'app-card rounded-3xl bg-fill-1 p-4',
].join(' ');

/**
 * Card grid, same arrangement as the knowledge-space grid
 * (`KnowledgeHomeNext.module.css`: `auto-fill` against a 300px minimum, 24px
 * gutters). Columns come from the container width, so every surface that lays
 * out app cards gets the same counts without counting columns in JS.
 */
export const appCardGridClassName =
  'grid gap-6 [grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr))]';
