/**
 * Deterministic, cluster-first layout for the Wiki page graph.
 *
 * Why not the previous evenly-spaced rings: every page of one type sat on the
 * same circle, so 120 pages produced one dense clump with overlapping labels —
 * readable for a dozen pages, unreadable for a wiki. WeKnora's graph reads
 * better because it is *force-directed per cluster*: pages of one type gather
 * into a blob, edges pull related pages together, and each blob gets a hull.
 *
 * Determinism matters more than physical realism here: the same graph must look
 * the same on every render, or the picture jumps whenever React re-renders. So
 * the simulation is seeded from each slug's own hash and run to completion once,
 * with no animation frames.
 */

export type GraphNode = { slug: string; title: string; page_type: string };
export type GraphEdge = { source: string; target: string };

export type LaidOutNode = GraphNode & {
  x: number;
  y: number;
  /** Edges touching this page; drives label priority and dot size. */
  degree: number;
  /** True for the pages that show a title: hull anchors and well-connected ones. */
  labelled: boolean;
  isolated: boolean;
};

export type Cluster = {
  type: string;
  /** Closed hull polygon in node coordinates; empty for a single node. */
  hull: { x: number; y: number }[];
  count: number;
};

export type Layout = {
  nodes: LaidOutNode[];
  clusters: Cluster[];
  bySlug: Map<string, LaidOutNode>;
  /** Every page type present, most common first: legend order. */
  types: string[];
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
  isolatedCount: number;
};

/** Page types in the order the product defines them, unknown types appended. */
const TYPE_ORDER = ['summary', 'entity', 'concept', 'aggregate', 'comparison'];

/** Stable pseudo-random in [0,1) from a string, so a re-render never reshuffles. */
function hashUnit(value: string, salt = 0): number {
  let hash = 2166136261 ^ salt;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  // >>> 0 keeps it unsigned; the multiply-mix spreads the low bits.
  return ((hash >>> 0) % 100000) / 100000;
}

function typeRank(type: string): number {
  const index = TYPE_ORDER.indexOf(type);
  return index === -1 ? TYPE_ORDER.length : index;
}

export function orderTypes(nodes: GraphNode[]): string[] {
  const seen = new Map<string, number>();
  for (const node of nodes) seen.set(node.page_type, (seen.get(node.page_type) ?? 0) + 1);
  return [...seen.keys()].sort((a, b) => {
    const rank = typeRank(a) - typeRank(b);
    if (rank !== 0) return rank;
    const count = (seen.get(b) ?? 0) - (seen.get(a) ?? 0);
    if (count !== 0) return count;
    return a.localeCompare(b);
  });
}

/** Iteration budget: enough for the clusters to separate, bounded so the render stays instant. */
const ITERATIONS = 320;
/**
 * Repulsion is all-pairs, so cost grows with the square of the page count. A
 * wiki beyond this size trades a little cluster tightness for staying
 * interactive; at 320 iterations a 600-page graph would otherwise block the
 * main thread for a second or more.
 */
function iterationsFor(count: number): number {
  if (count <= 160) return ITERATIONS;
  if (count <= 400) return 220;
  return 140;
}
const LABEL_BUDGET = 26;

/**
 * Lay out one cluster's nodes around its own centre.
 *
 * The forces are deliberately simple (repulsion, edge springs, pull to the
 * cluster centre, pull to the origin). Adding link-specific stiffness or charge
 * scaling made no visible difference at wiki sizes and only added knobs.
 */
function simulate(
  nodes: GraphNode[],
  edges: GraphEdge[],
  centres: Map<string, { x: number; y: number }>,
  spread: number,
): Map<string, { x: number; y: number }> {
  const positions = new Map<string, { x: number; y: number }>();
  const grouped = new Map<string, GraphNode[]>();
  for (const node of nodes) {
    const group = grouped.get(node.page_type) ?? [];
    group.push(node);
    grouped.set(node.page_type, group);
  }

  // Start every page near its cluster centre, jittered by its own hash. A purely
  // symmetric start makes repulsion explode along a line.
  for (const [type, group] of grouped) {
    const centre = centres.get(type) ?? { x: 0, y: 0 };
    const ring = Math.max(18, spread * 0.34);
    for (const node of group) {
      const angle = hashUnit(node.slug, 1) * Math.PI * 2;
      const distance = ring * (0.35 + 0.65 * hashUnit(node.slug, 2));
      positions.set(node.slug, {
        x: centre.x + Math.cos(angle) * distance,
        y: centre.y + Math.sin(angle) * distance,
      });
    }
  }

  const present = new Set(nodes.map(node => node.slug));
  const links = edges.filter(edge => present.has(edge.source) && present.has(edge.target));
  const typeOf = new Map(nodes.map(node => [node.slug, node.page_type]));
  const velocity = new Map(nodes.map(node => [node.slug, { x: 0, y: 0 }]));
  const steps = iterationsFor(nodes.length);

  for (let step = 0; step < steps; step += 1) {
    // Cooling: forces shrink so the picture settles instead of oscillating.
    const cooling = 1 - step / steps;

    for (let i = 0; i < nodes.length; i += 1) {
      const a = nodes[i];
      const pa = positions.get(a.slug)!;
      const va = velocity.get(a.slug)!;

      for (let j = i + 1; j < nodes.length; j += 1) {
        const b = nodes[j];
        const pb = positions.get(b.slug)!;
        const dx = pa.x - pb.x;
        const dy = pa.y - pb.y;
        const distance = Math.hypot(dx, dy) || 0.01;
        // Pages of one type are pushed apart less than pages of different types:
        // the cluster should read as a blob, not as two blobs sharing a spot.
        const sameType = a.page_type === b.page_type;
        const strength = (sameType ? 900 : 2600) / (distance * distance);
        const fx = (dx / distance) * strength;
        const fy = (dy / distance) * strength;
        va.x += fx;
        va.y += fy;
        const vb = velocity.get(b.slug)!;
        vb.x -= fx;
        vb.y -= fy;
      }
    }

    // Springs along edges, shorter within a cluster than across clusters.
    for (const edge of links) {
      const pa = positions.get(edge.source)!;
      const pb = positions.get(edge.target)!;
      const dx = pb.x - pa.x;
      const dy = pb.y - pa.y;
      const distance = Math.hypot(dx, dy) || 0.01;
      const rest = typeOf.get(edge.source) === typeOf.get(edge.target) ? 52 : 150;
      const force = (distance - rest) * 0.055;
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      const va = velocity.get(edge.source)!;
      const vb = velocity.get(edge.target)!;
      va.x += fx;
      va.y += fy;
      vb.x -= fx;
      vb.y -= fy;
    }

    for (const node of nodes) {
      const position = positions.get(node.slug)!;
      const v = velocity.get(node.slug)!;
      const centre = centres.get(node.page_type) ?? { x: 0, y: 0 };
      // Pull home, and a weaker pull toward the origin so clusters stay in frame.
      v.x += (centre.x - position.x) * 0.028;
      v.y += (centre.y - position.y) * 0.028;
      v.x -= position.x * 0.004;
      v.y -= position.y * 0.004;

      v.x *= 0.72;
      v.y *= 0.72;
      // Clamp per step: one very close pair must not fling a node off-canvas.
      const speed = Math.hypot(v.x, v.y);
      const limit = 18 * cooling + 2;
      if (speed > limit) {
        v.x = (v.x / speed) * limit;
        v.y = (v.y / speed) * limit;
      }
      position.x += v.x;
      position.y += v.y;
    }
  }
  return positions;
}

/** Andrew's monotone chain. Returns a closed point list, or [] for <3 points. */
export function convexHull(points: { x: number; y: number }[]): { x: number; y: number }[] {
  if (points.length < 3) return [];
  const sorted = [...points].sort((a, b) => (a.x === b.x ? a.y - b.y : a.x - b.x));
  const cross = (
    origin: { x: number; y: number },
    a: { x: number; y: number },
    b: { x: number; y: number },
  ) => (a.x - origin.x) * (b.y - origin.y) - (a.y - origin.y) * (b.x - origin.x);

  const build = (source: { x: number; y: number }[]) => {
    const chain: { x: number; y: number }[] = [];
    for (const point of source) {
      while (chain.length >= 2 && cross(chain[chain.length - 2], chain[chain.length - 1], point) <= 0) {
        chain.pop();
      }
      chain.push(point);
    }
    chain.pop();
    return chain;
  };

  return [...build(sorted), ...build([...sorted].reverse())];
}

/** Push each hull vertex outward from the centroid so dots sit inside the blob. */
function inflate(hull: { x: number; y: number }[], radius: number): { x: number; y: number }[] {
  if (!hull.length) return hull;
  const cx = hull.reduce((sum, point) => sum + point.x, 0) / hull.length;
  const cy = hull.reduce((sum, point) => sum + point.y, 0) / hull.length;
  return hull.map(({ x, y }) => {
    const dx = x - cx;
    const dy = y - cy;
    const distance = Math.hypot(dx, dy) || 1;
    return { x: x + (dx / distance) * radius, y: y + (dy / distance) * radius };
  });
}

export function layoutWikiGraph(nodes: GraphNode[], edges: GraphEdge[]): Layout {
  const types = orderTypes(nodes);
  // Cluster centres on a ring. One type sits at the origin; more types fan out,
  // bigger clusters further out so a 60-page blob gets room to breathe.
  const clusterSizes = new Map<string, number>();
  for (const node of nodes) clusterSizes.set(node.page_type, (clusterSizes.get(node.page_type) ?? 0) + 1);
  const total = Math.max(1, nodes.length);
  const ringRadius = 60 + Math.sqrt(total) * 46;
  const centres = new Map<string, { x: number; y: number }>();
  types.forEach((type, index) => {
    if (types.length === 1) {
      centres.set(type, { x: 0, y: 0 });
      return;
    }
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / types.length;
    const weight = (clusterSizes.get(type) ?? 1) / total;
    const distance = ringRadius * (0.72 + weight * 0.9);
    centres.set(type, { x: Math.cos(angle) * distance, y: Math.sin(angle) * distance * 0.78 });
  });

  const spread = 60 + Math.sqrt(total) * 40;
  const positions = simulate(nodes, edges, centres, spread);

  const degree = new Map<string, number>();
  const present = new Set(nodes.map(node => node.slug));
  for (const edge of edges) {
    if (!present.has(edge.source) || !present.has(edge.target)) continue;
    degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
    degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
  }

  // Label budget: the most connected pages, plus one anchor per cluster so a
  // blob is never anonymous. Everything else stays a bare dot.
  const ranked = [...nodes].sort((a, b) => (degree.get(b.slug) ?? 0) - (degree.get(a.slug) ?? 0));
  const labelled = new Set(ranked.slice(0, LABEL_BUDGET).map(node => node.slug));
  for (const type of types) {
    const anchor = nodes
      .filter(node => node.page_type === type)
      .sort((a, b) => (degree.get(b.slug) ?? 0) - (degree.get(a.slug) ?? 0))[0];
    if (anchor) labelled.add(anchor.slug);
  }

  const laidOut: LaidOutNode[] = nodes.map(node => {
    const point = positions.get(node.slug)!;
    const links = degree.get(node.slug) ?? 0;
    return {
      ...node,
      x: point.x,
      y: point.y,
      degree: links,
      labelled: labelled.has(node.slug),
      isolated: links === 0,
    };
  });

  const clusters: Cluster[] = types.map(type => {
    const members = laidOut.filter(node => node.page_type === type);
    return {
      type,
      // A single page gets no hull: a one-point polygon renders as nothing, and
      // a circle around it would read as a second, smaller node.
      hull: inflate(convexHull(members), 26),
      count: members.length,
    };
  });

  const xs = laidOut.map(node => node.x);
  const ys = laidOut.map(node => node.y);
  return {
    nodes: laidOut,
    clusters,
    bySlug: new Map(laidOut.map(node => [node.slug, node])),
    types,
    bounds: {
      minX: Math.min(...xs),
      maxX: Math.max(...xs),
      minY: Math.min(...ys),
      maxY: Math.max(...ys),
    },
    isolatedCount: laidOut.filter(node => node.isolated).length,
  };
}
