import type { WikiGraph, WikiGraphNode } from '~/api/knowledgeProviderWiki';

/**
 * Add one `ego` slice to the canvas that is already drawn.
 *
 * The provider never returns a cursor, so the graph grows by union: the opening
 * `overview` stays as the base and every drill-down contributes the nodes and
 * links it learned. Deduplicating by slug keeps the layout's input stable —
 * re-adding a node with a different object identity would restart the whole
 * force simulation and yank the picture while the reader is looking at it.
 */
export function mergeWikiGraph(base: WikiGraph, addition: WikiGraph | null | undefined): WikiGraph {
  if (!addition) return base;
  const nodes: WikiGraphNode[] = base.nodes.slice();
  const seen = new Set(nodes.map(node => node.slug));
  for (const node of addition.nodes) {
    if (seen.has(node.slug)) continue;
    seen.add(node.slug);
    nodes.push(node);
  }
  const edges = base.edges.slice();
  const drawn = new Set(edges.map(edge => `${edge.source}\u0000${edge.target}`));
  for (const edge of addition.edges) {
    if (edge.source === edge.target) continue;
    const key = `${edge.source}\u0000${edge.target}`;
    if (drawn.has(key)) continue;
    drawn.add(key);
    edges.push(edge);
  }
  // The total belongs to the opening overview: it is the size of the whole wiki,
  // not of the part that happens to be on screen.
  return {
    nodes,
    edges,
    ...(base.meta ? { meta: { ...base.meta, returned: nodes.length } } : {}),
  };
}

/**
 * Whether a page still has neighbours the canvas has not drawn yet.
 *
 * `link_count` is the provider's total degree; `drawnDegree` counts the edges on
 * screen. A page without the hint (an older backend) never advertises an
 * expansion, but double-click still asks for one.
 */
export function canExpand(node: WikiGraphNode | undefined, drawnDegree: number): boolean {
  return !!node && typeof node.link_count === 'number' && node.link_count > drawnDegree;
}
