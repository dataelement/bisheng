import { canExpand, mergeWikiGraph } from './wikiGraphMerge';
import type { WikiGraph } from '~/api/knowledgeProviderWiki';

const page = (slug: string, linkCount?: number) => ({
  slug,
  title: slug,
  page_type: 'entity',
  ...(linkCount === undefined ? {} : { link_count: linkCount }),
});

const overview: WikiGraph = {
  nodes: [page('a', 3), page('b')],
  edges: [{ source: 'a', target: 'b' }],
  meta: { mode: 'overview', total: 900, returned: 2, truncated: true },
};

const ego: WikiGraph = {
  nodes: [page('a', 3), page('c', 1)],
  edges: [
    { source: 'a', target: 'c' },
    { source: 'a', target: 'b' }, // already drawn
    { source: 'd', target: 'd' }, // self-loop, never a real link
  ],
  meta: { mode: 'ego', total: 900, returned: 2, truncated: true, center: 'a', depth: 1 },
};

describe('mergeWikiGraph', () => {
  it('unions nodes and edges without duplicating what is already drawn', () => {
    const merged = mergeWikiGraph(overview, ego);
    expect(merged.nodes.map(node => node.slug)).toEqual(['a', 'b', 'c']);
    expect(merged.edges).toEqual([
      { source: 'a', target: 'b' },
      { source: 'a', target: 'c' },
    ]);
  });

  it('keeps the overview total so the truncation hint stays about the whole wiki', () => {
    const merged = mergeWikiGraph(overview, ego);
    expect(merged.meta).toEqual({ mode: 'overview', total: 900, returned: 3, truncated: true });
  });

  it('returns the base untouched when there is no expansion yet', () => {
    expect(mergeWikiGraph(overview, null)).toBe(overview);
  });

  it('does not copy metadata onto a base that never had any', () => {
    const legacy: WikiGraph = { nodes: [page('a')], edges: [] };
    expect(mergeWikiGraph(legacy, ego).meta).toBeUndefined();
  });
});

describe('canExpand', () => {
  it('offers expansion only while the page has undrawn neighbours', () => {
    expect(canExpand(page('a', 3), 1)).toBe(true);
    expect(canExpand(page('a', 3), 3)).toBe(false);
    // No hint from an older backend: never advertise, but do not block either.
    expect(canExpand(page('a'), 0)).toBe(false);
    expect(canExpand(undefined, 0)).toBe(false);
  });
});
