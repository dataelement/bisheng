import { useReducedMotion } from 'framer-motion';

/** Measured reorders are cheap up to this many cards; past it the list stops animating. */
const APP_CARD_ANIMATION_LIMIT = 48;

interface AppCardLayout {
  /** Whether the cards should glide to their new slots on this render. */
  animate: boolean;
  /** Token for `AgentCard`'s `layoutDependency`; `undefined` turns the motion off. */
  layoutOrder: string | undefined;
}

/**
 * The knowledge-space home's card-motion contract, shared by every list of app
 * cards: position-only layout animation that runs off a token of the visible
 * ids, so the cards that survive a tab switch / filter glide to their new slots
 * while the ones that left simply unmount.
 *
 * Bounded on purpose: framer measures every card before and after a reorder, so
 * a long list (or a user who asked for reduced motion) keeps plain cards.
 */
export function useAppCardLayout(ids: ReadonlyArray<string | number>): AppCardLayout {
  const reduceMotion = useReducedMotion();
  const animate = !reduceMotion && ids.length <= APP_CARD_ANIMATION_LIMIT;
  return { animate, layoutOrder: animate ? ids.map(String).join('|') : undefined };
}

/** Per-card stagger, so a row of cards does not all start at the same instant. */
export function appCardLayoutDelay(animate: boolean, index: number): number {
  return animate ? Math.min(index * 0.02, 0.12) : 0;
}